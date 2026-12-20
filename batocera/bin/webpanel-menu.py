#!/usr/bin/env python3
"""The web panel's menu on the TV, for Batocera: "Web Panel" in Ports opens it full screen (ports/Web Panel.sh).

It shows the panel's address with a QR code for phones, gives an account a one-time password, restarts the panel
or its stream, and shows how the panel runs. Its menus are dialog's; a controller works it through the keys that
Web Panel.sh.keys gives its buttons (confirm and back as everywhere in Batocera, the d-pad to move). The RetroPie
menu (app/menu/arcade-panel-menu) needs RetroPie's own controller tools, so Batocera gets this smaller one."""
import os
import shutil
import subprocess
import sys

BASE = os.environ.get("ARCADE_BASE", "/userdata/system/retropie-web")
APP = os.environ.get("ARCADE_APP_DIR", os.path.join(BASE, "app"))
sys.path.insert(0, APP)
import accounts                         # noqa: E402  (the panel's own, in app/)

SERVICE = os.path.join(BASE, "bin", "retropie-web")
LOG = "/userdata/system/logs/retropie-web.log"
BACKTITLE = "RetroPie-Web: the arcade's web panel"


def dialog(*args):
    """Run dialog; returns (exit code, answer). The screen goes to the terminal, the answer comes on stderr."""
    p = subprocess.run(["dialog", "--backtitle", BACKTITLE, *args], stderr=subprocess.PIPE)
    return p.returncode, p.stderr.decode(errors="replace").strip()


def menu(title, text, items, cancel="Back"):
    flat = [x for item in items for x in item]
    rows = min(len(items), 12)
    rc, out = dialog("--title", title, "--cancel-label", cancel, "--no-tags",
                     "--menu", text, str(rows + 8), "70", str(rows), *flat)
    return out if rc == 0 else None


def message(title, text, height=10):
    dialog("--title", title, "--msgbox", text, str(height), "70")


def confirm(title, text):
    return dialog("--title", title, "--yesno", text, "9", "70")[0] == 0


def addresses():
    out = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, universal_newlines=True).stdout
    ips = [line.split()[3].split("/")[0] for line in out.splitlines() if len(line.split()) > 3]
    return ["http://%s/" % ip for ip in ips] or ["http://%s.local/" % os.uname().nodename.lower()]


def wait_key():
    """Until a key (a button, through the keys file) is pressed."""
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        os.read(fd, 16)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def show_address():
    urls = addresses()
    lines = ["Open the panel in a browser on a phone, tablet or PC in the same network:", ""]
    lines += ["   " + u for u in urls]
    qr = ""
    try:
        import io
        import qrcode
        q = qrcode.QRCode(border=2)
        q.add_data(urls[0])
        buf = io.StringIO()
        q.print_ascii(out=buf, invert=True)
        qr = buf.getvalue()
    except Exception:                   # no qrcode module: the address alone
        pass
    text = "\n".join(lines) + "\n\n"
    if qr:
        text += "Or scan this with a phone:\n\n" + qr + "\n"
    text += "\nPress a button to go back."
    # (with \r: dialog may leave the terminal without its own newline handling)
    sys.stdout.write("\033[2J\033[H" + text.replace("\r\n", "\n").replace("\n", "\r\n"))
    sys.stdout.flush()
    wait_key()


def accounts_menu():
    title = "Accounts"
    while True:
        users = accounts.read()
        if not users:
            message(title, "There are no accounts. Install the panel again to get the first one (admin / admin).", 7)
            return
        items = [(name, "%-24s %s" % (name, accounts.ROLE_NAMES[a["role"]])) for name, a in users.items()]
        name = menu(title, "Choose an account to give it a one-time password. Its owner chooses their own "
                           "password with it at the next sign-in.", items)
        if name is None:
            return
        if not confirm(title, "Give %s a one-time password? Their current password stops working and they are "
                              "signed out everywhere." % name):
            continue
        users = accounts.read()                     # as it is now (the panel may have changed it meanwhile)
        if name not in users:
            continue
        pw = accounts.one_time_password()
        users[name] = dict(users[name], hash=accounts.hash_password(pw), change=True)
        accounts.write(users)
        message(title, "One-time password for %s:\n\n        %s\n\nThey choose their own password when they first "
                       "sign in. This one is not shown again." % (name, pw), 12)


def run_service(*args):
    p = subprocess.run(["/bin/bash", SERVICE, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True)
    return p.returncode, p.stdout.strip()


def restart(part):
    title = "Restart"
    what = {"": "the web panel (everyone using it is disconnected for a moment)",
            "stream": "the video stream (viewers see it again in a few seconds)"}[part]
    if not confirm(title, "Restart %s?" % what):
        return
    dialog("--title", title, "--infobox", "Restarting...", "5", "40")
    rc, out = run_service("restart", *([part] if part else []))
    message(title, "Done." if rc == 0 else "That did not work:\n\n" + out[-400:], 8 if rc == 0 else 14)


def status():
    rc, out = run_service("status")
    try:
        with open(LOG, errors="replace") as f:
            tail = f.readlines()[-200:]
    except OSError:
        tail = []
    path = "/tmp/retropie-web-status.txt"
    with open(path, "w") as f:
        f.write(out + "\n\nThe log's last lines (%s):\n\n" % LOG + "".join(tail))
    dialog("--title", "How the panel runs", "--exit-label", "Back", "--textbox", path, "0", "0")


def main():
    os.environ.setdefault("ESCDELAY", "25")       # Esc (back) acts at once instead of after a second
    if not shutil.which("dialog"):
        sys.exit("dialog is missing")
    while True:
        choice = menu("Web Panel", "Play and watch the arcade from a browser.",
                      [("address", "Show the panel's address (with a QR code)"),
                       ("accounts", "Accounts: give one a one-time password"),
                       ("restart", "Restart the web panel"),
                       ("stream", "Restart the video stream"),
                       ("status", "How the panel runs (and its log)")], cancel="Quit")
        if choice is None:
            break
        {"address": show_address, "accounts": accounts_menu, "restart": lambda: restart(""),
         "stream": lambda: restart("stream"), "status": status}[choice]()
    subprocess.run(["clear"])


if __name__ == "__main__":
    main()
