#!/usr/bin/env python3
"""The full-screen progress screen while Batocera installs the web panel from its boot drive (batocera/bin/sd-card.sh).

sd-card.sh copies this file into Batocera's Pygame system as a hidden game (/userdata/roms/pygame/
retropie-web-install.pygame) before EmulationStation reads its game lists, and starts it through EmulationStation's
API. ES then treats it as a game: it ignores the controllers meanwhile and comes back when this ends. It runs with
the Pygame system's own Python (pygame draws through SDL on every Batocera board, also on the Pi 3, which has no X
server for a terminal).

Redrawn every half second, from what sd-card.sh writes to /var/run/retropie-web-card/status (KEY=VALUE lines: see
read_status) and what the installer writes as it goes (its progress file, PERCENT<tab>WHAT, and its log):
  start, network, install   each step as it runs and how long it has been running, the installer's last messages;
                            while it waits for the network, how much longer it waits
  done                      the panel's address with a QR code, and how to sign in
  failed                    what went wrong, whether it tries again at the next start, where the log is
On the result, any button or key closes it, and it closes by itself after 90 seconds (60 after a failure), as on
RetroPie (tools/sd-card.sh). Before that only Batocera's exit combination (Hotkey + Start) closes it: the
installation goes on, and sd-card.sh shows the steps as EmulationStation notifications instead.

It tells sd-card.sh what happened in /var/run/retropie-web-card/screen: "shown" once it is on the screen, then
"closed HOW PHASE" (HOW: button, timeout or quit; PHASE: what it showed), or "failed WHY" when it cannot draw.
When no install from the boot drive runs (no status, or the sd-card.sh that wrote it has ended: a leftover entry,
from an arcade switched off before sd-card.sh took the screen away again), it ends at once, "closed stale", without
taking the screen.

  install-screen.py --render OUT.png [--size WxH]   (for testing: one frame of the current status, drawn off screen)
"""
import os
import sys
import textwrap
import time
import warnings

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
warnings.filterwarnings("ignore")             # (pygame's own about pkg_resources and AVX2, into ES's launch log)

RUN = os.environ.get("RETROPIE_WEB_CARD_RUN", "/var/run/retropie-web-card")
STATUS = os.path.join(RUN, "status")
REPORT = os.path.join(RUN, "screen")
TRIES = 3
RESULT_SECONDS = {"done": 90, "failed": 60}  # then it closes by itself (RetroPie's card install waits as long)
GRACE = 1.5                                   # seconds after the result appears in which presses do not close it
FONT = "/usr/share/fonts/dejavu/DejaVuSansMono.ttf"
FONT_BOLD = "/usr/share/fonts/dejavu/DejaVuSansMono-Bold.ttf"
DRIVE_LOG = "retropie-web-install.log"
ARCADE_LOG = "/userdata/system/logs/retropie-web-install.log"

BLACK, WHITE, GREY, DIM = (0, 0, 0), (235, 235, 235), (170, 170, 170), (120, 120, 120)
GREEN, YELLOW, RED, BAR = (110, 220, 110), (240, 200, 80), (240, 110, 100), (70, 150, 230)


def report(text):
    try:
        with open(REPORT + ".new", "w") as f:
            f.write(text + "\n")
        os.replace(REPORT + ".new", REPORT)
    except OSError:
        pass


def read_status():
    """sd-card.sh's status file as a dict. phase: start, network, install, done or failed; since: when that phase
    began; started: when this try began; try, and tries (how many in all); pid: sd-card.sh's process; until: when
    the wait for the network ends; log and from: the log
    file and where this try's messages begin in it; progress: the installer's progress file; url and admin (done:
    the panel's address, 1 when the installer made the admin account, 0 when it left out the Ports entry
    (menu)); reason, again and drivelog (failed:
    what went wrong, 1 when it tries again at the next start, 1 when the log is on the drive too)."""
    st = {}
    try:
        with open(STATUS, errors="replace") as f:
            for line in f:
                key, sep, value = line.rstrip("\n").partition("=")
                if sep:
                    st[key] = value
    except OSError:
        pass
    return st


def number(st, key, default=0):
    try:
        return int(st.get(key, ""))
    except ValueError:
        return default


def stale(st):
    """True when no install from the boot drive runs: the status is gone (the arcade started again since) or the
    sd-card.sh that wrote it has ended. sd-card.sh starts the screen only while it runs, so this is a leftover."""
    if not st:
        return True
    pid = number(st, "pid")
    if pid <= 0:
        return False                          # (no process id in the status: shown as before)
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return b"sd-card.sh" not in f.read()
    except OSError:
        return True


def clock(seconds):
    seconds = max(0, int(seconds))
    return "%d:%02d" % divmod(seconds, 60)


def progress_now(st):
    """(percent, what, since) from the installer's progress file; since = when it was written (the step's start)."""
    path = st.get("progress", "")
    try:
        with open(path, errors="replace") as f:
            pct, _, what = f.readline().rstrip("\n").partition("\t")
        return int(pct), what, os.stat(path).st_mtime
    except (OSError, ValueError):
        return None, "", None


def log_tail(st, count):
    """The last lines of this try's messages in the log (at most count)."""
    path = st.get("log", ARCADE_LOG)
    start = number(st, "from")
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            begin = max(start, size - 16384)
            f.seek(begin)
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    lines = data.split("\n")
    if begin > start and lines:
        lines = lines[1:]                     # (the first one is cut)
    lines = [line.rstrip() for line in lines if line.strip() and not line.startswith(("====", "--  "))]
    return lines[-count:] if count > 0 else []


def address(st):
    url = st.get("url", "")
    if url:
        return url
    try:                                      # (not in the status: the first IPv4 address, as sd-card.sh finds it)
        import subprocess
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, universal_newlines=True).stdout.split()
        return "http://%s/" % out[3].split("/")[0]
    except (OSError, IndexError):
        return "http://%s.local/" % os.uname().nodename.lower()


def qr_matrix(text):
    try:
        import qrcode
    except ImportError:
        return None
    q = qrcode.QRCode(border=2)
    q.add_data(text)
    q.make(fit=True)
    return q.get_matrix()


class Screen:
    def __init__(self, pygame, surface):
        self.pg, self.surface = pygame, surface
        self.w, self.h = surface.get_size()
        size = max(10, min(self.h // 28, self.w // 48))
        self.font = self.load(FONT, size)
        self.bold = self.load(FONT_BOLD, size)
        self.big = self.load(FONT_BOLD, int(size * 1.5))
        self.line = self.font.get_linesize()
        self.cw = max(1, self.font.size("M")[0])
        self.margin = max(8, self.w // 40)
        self.cols = max(20, (self.w - 2 * self.margin) // self.cw)
        self.started = time.time()
        self.result_since = None
        self.qr = None

    def load(self, path, size):
        try:
            return self.pg.font.Font(path, size)
        except Exception:                     # (no DejaVu: pygame's own font)
            return self.pg.font.Font(None, int(size * 1.3))

    # ------------------------------------------------------------------------------------------- drawing
    def text(self, x, y, text, color=WHITE, font=None):
        font = font or self.font
        img = font.render(text, True, color)
        self.surface.blit(img, (x, y))
        return img.get_width()

    def para(self, y, text, color=WHITE, font=None, cols=None, x=None):
        """Wrapped text from y; returns the y below it."""
        font = font or self.font
        x = self.margin if x is None else x
        cols = cols or self.cols
        if font is self.big:
            cols = max(10, int(cols / 1.5))
        for line in textwrap.wrap(text, cols) or [""]:
            self.text(x, y, line, color, font)
            y += font.get_linesize()
        return y

    def header(self, title, color, st):
        y = self.margin
        total = time.time() - number(st, "started", int(self.started))
        right = clock(total)
        rw = self.bold.size(right)[0]
        title_cols = max(10, self.cols - len(right) - 2)
        for i, line in enumerate(textwrap.wrap(title, title_cols)):
            self.text(self.margin, y, line, color, self.bold)
            if i == 0:
                self.text(self.w - self.margin - rw, y, right, GREY, self.bold)
            y += self.line
        return y + self.line // 2

    def footer(self, text, color=GREY):
        lines = textwrap.wrap(text, self.cols)
        y = self.h - self.margin - len(lines) * self.line
        for line in lines:
            self.text(self.margin, y, line, color)
            y += self.line
        return self.h - self.margin - len(lines) * self.line

    def messages(self, st, top, bottom, title="Messages:"):
        """The installer's last messages between top and bottom."""
        count = (bottom - top) // self.line - 1
        if count < 2:
            return
        lines = []
        for line in log_tail(st, count):
            lines += textwrap.wrap(line, self.cols - 2, subsequent_indent="    ") or [""]
        lines = lines[-count:]
        if not lines:
            return
        self.text(self.margin, top, title, DIM)
        y = top + self.line
        for line in lines:
            color = RED if line.startswith("xx") else YELLOW if line.startswith("!!") else GREY
            self.text(self.margin + self.cw * 2, y, line, color)
            y += self.line

    def bar(self, y, percent):
        height = max(6, self.line // 2)
        width = self.w - 2 * self.margin
        self.pg.draw.rect(self.surface, DIM, (self.margin, y, width, height), 1)
        fill = int((width - 4) * max(0, min(100, percent)) / 100)
        if fill > 0:
            self.pg.draw.rect(self.surface, BAR, (self.margin + 2, y + 2, fill, height - 4))
        return y + height + self.line // 2

    def draw_qr(self, x, y, size, url):
        if self.qr is None or self.qr[0] != url:
            self.qr = (url, qr_matrix(url))
        m = self.qr[1]
        if not m:
            return 0
        n = len(m)
        cell = size // n
        if cell < 2:
            return 0
        side = cell * n
        self.pg.draw.rect(self.surface, (255, 255, 255), (x, y, side, side))
        for r, row in enumerate(m):
            for c, dark in enumerate(row):
                if dark:
                    self.pg.draw.rect(self.surface, BLACK, (x + c * cell, y + r * cell, cell, cell))
        return side

    # ------------------------------------------------------------------------------------------- the screens
    def draw(self, st, now):
        self.surface.fill(BLACK)
        phase = st.get("phase", "start")
        if phase == "done":
            self.draw_done(st, now)
        elif phase == "failed":
            self.draw_failed(st, now)
        else:
            self.draw_progress(st, phase, now)

    def draw_progress(self, st, phase, now):
        y = self.header("Installing the arcade web panel (put on the boot drive from a PC)", WHITE, st)
        y = self.para(y, "This takes a few minutes and needs the internet. Please leave the arcade on.", GREY)
        y += self.line
        since = number(st, "since", int(now))
        tried, tries = number(st, "try", 1), number(st, "tries", TRIES)
        if phase == "network":
            left = number(st, "until", int(now)) - now
            y = self.para(y, "Waiting for an internet connection...  %s" % clock(now - since), YELLOW, self.bold)
            if tried < tries:
                then = "It waits %s more, then tries again at the next start." % clock(left)
            else:                             # (sd-card.sh gives up after this one)
                then = ("It waits %s more. This is the last try: after that it gives up, and the panel has to be "
                        "put on the drive from a PC once more." % clock(left))
            y = self.para(y, then + " Is a network cable plugged in, or Wi-Fi set up (main menu > Network "
                                    "settings)?", WHITE)
            y = self.para(y, "To set up Wi-Fi now: Hotkey + Start closes this screen; the installation goes on as "
                             "soon as the arcade is online.", GREY)
        elif phase == "install":
            percent, what, step_since = progress_now(st)
            if percent is None:
                percent, what, step_since = 0, "Starting the installer", since
            y = self.bar(y, percent)
            y = self.para(y, "%d%%  %s...  %s" % (percent, what, clock(now - step_since)), WHITE, self.bold)
        else:
            y = self.para(y, "Waiting for the arcade to finish starting...  %s" % clock(now - since), WHITE,
                          self.bold)
        y += self.line // 2
        bottom = self.footer("Try %d of %d. Hotkey + Start hides this screen; the installation goes on, and "
                             "EmulationStation shows its steps." % (tried, tries))
        self.messages(st, y, bottom - self.line // 2)

    def result_footer(self, phase, now):
        left = RESULT_SECONDS[phase] - (now - self.result_since)
        return self.footer("Press any button to continue. EmulationStation comes back by itself in %s."
                           % clock(left), WHITE)

    def draw_done(self, st, now):
        url = address(st)
        y = self.header("The arcade web panel is installed.", GREEN, st)
        bottom = self.result_footer("done", now)
        wide = self.w >= self.h * 1.4
        text_cols = self.cols * 55 // 100 if wide else self.cols
        y = self.para(y, "Open the panel in a browser on a phone, tablet or PC in the same network:", cols=text_cols)
        y += self.line // 2
        y = self.para(y, url, WHITE, self.big, cols=text_cols)
        y += self.line
        if st.get("admin") == "1":
            sign_in = 'Sign in as "admin" with the password "admin"; you then choose your own.'
        else:
            sign_in = "Sign in with your account, as before (the panel's accounts were kept)."
        y = self.para(y, sign_in, cols=text_cols)
        if st.get("menu") != "0":             # (not installed with --no-menu)
            y += self.line // 2
            y = self.para(y, "Ports > Web Panel on this screen shows the address again, with a QR code.", GREY,
                          cols=text_cols)
        if wide:                              # the QR code right of the text
            x0 = self.margin + (text_cols + 2) * self.cw
            top = self.margin + self.line * 2
            size = min(self.w - self.margin - x0, bottom - top - self.line * 2, self.h * 6 // 10)
            self.text(x0, top, "Or scan this with a phone:", GREY)
            self.draw_qr(x0, top + self.line * 3 // 2, size, url)
        else:                                 # below it
            top = y + self.line
            size = min(self.w - 2 * self.margin, bottom - top - self.line * 2)
            if size >= self.line * 4:
                self.text(self.margin, top, "Or scan this with a phone:", GREY)
                self.draw_qr(self.margin, top + self.line * 3 // 2, size, url)

    def draw_failed(self, st, now):
        tried = number(st, "try", 1)
        y = self.header("The arcade web panel could not be installed.", RED, st)
        bottom = self.result_footer("failed", now)
        reason = st.get("reason") or "The installer stopped with an error."
        y = self.para(y, "What went wrong:", YELLOW, self.bold)
        y = self.para(y, reason, YELLOW, x=self.margin + self.cw * 2, cols=self.cols - 2)
        y += self.line // 2
        if st.get("again") == "1":
            y = self.para(y, "It tries again the next time the arcade starts (this was try %d of %d)."
                          % (tried, number(st, "tries", TRIES)))
            if "internet" in reason.lower():
                y = self.para(y, "Connect the arcade to the internet before that: a network cable, or Wi-Fi in the "
                                 "main menu > Network settings.", GREY)
        else:
            y = self.para(y, "It does not try again (it tried %d times). To install the panel, put it on the drive "
                             "from a PC once more, or install it from a PC over the network." % tried)
        y += self.line // 2
        where = "/userdata/system/logs/retropie-web-install.log on the arcade"
        if st.get("drivelog") == "1":
            where = "%s on the boot drive (the BATOCERA partition), and %s" % (DRIVE_LOG, where)
        y = self.para(y, "The log: " + where + ".", GREY)
        y += self.line // 2
        self.messages(st, y, bottom - self.line // 2, "Last messages:")


class Close(Exception):
    """Ends the screen; how: button, timeout or quit."""
    def __init__(self, how):
        Exception.__init__(self, how)
        self.how = how


def is_press(pg, event):
    if event.type in (pg.KEYDOWN, pg.JOYBUTTONDOWN, getattr(pg, "CONTROLLERBUTTONDOWN", -1)):
        return True
    return event.type == pg.JOYHATMOTION and event.value != (0, 0)


def is_quit(pg, event):
    """The window closed: Batocera's exit combination (Hotkey + Start) sends Alt+F4 to the game."""
    if event.type == pg.QUIT:
        return True
    return event.type == pg.KEYDOWN and event.key == pg.K_F4 and event.mod & pg.KMOD_ALT


def render(out, size):
    """--render: one frame of the current status into a picture (no window)."""
    import pygame
    pygame.font.init()                        # (plain surfaces and fonts need no display)
    w, h = (int(v) for v in size.lower().split("x"))
    surface = pygame.Surface((w, h))
    screen = Screen(pygame, surface)
    st = read_status()
    now = time.time()
    screen.started = now - 75
    screen.result_since = now - 5
    screen.draw(st, now)
    pygame.image.save(surface, out)


def main():
    if "--render" in sys.argv:
        args = sys.argv[1:]
        out = args[args.index("--render") + 1]
        size = args[args.index("--size") + 1] if "--size" in args else "1280x720"
        render(out, size)
        return 0
    if stale(read_status()):                  # a leftover entry: EmulationStation comes back at once
        report("closed stale")
        return 0
    try:
        import pygame
        pygame.display.init()
        pygame.font.init()
        surface = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        pygame.mouse.set_visible(False)
    except Exception as e:                    # no display to draw on: sd-card.sh uses notifications instead
        report("failed %s" % str(e).replace("\n", " ")[:200])
        return 4
    try:
        pygame.joystick.init()
        pads = [pygame.joystick.Joystick(i) for i in range(pygame.joystick.get_count())]
    except Exception:
        pads = []
    screen = Screen(pygame, surface)
    shown = False
    st, phase, final = {}, "start", False
    last_draw = 0.0
    try:
        while True:
            now = time.time()
            if now - last_draw >= 0.5:        # the status twice a second, the controllers 20 times
                st = read_status()
                phase = st.get("phase", "start")
                final = phase in RESULT_SECONDS
                if final and screen.result_since is None:
                    screen.result_since = now
            for event in pygame.event.get():
                if event.type == getattr(pygame, "JOYDEVICEADDED", -1):
                    try:
                        pads.append(pygame.joystick.Joystick(event.device_index))
                    except Exception:
                        pass
                if is_quit(pygame, event):
                    raise Close("quit")
                if final and is_press(pygame, event) and now - screen.result_since >= GRACE:
                    raise Close("button")
            if final and now - screen.result_since >= RESULT_SECONDS[phase]:
                raise Close("timeout")
            if now - last_draw >= 0.5:
                screen.draw(st, now)
                pygame.display.flip()
                last_draw = now
                if not shown:
                    report("shown")
                    shown = True
            time.sleep(0.05)
    except Close as c:
        report("closed %s %s" % (c.how, phase))
    except Exception as e:
        report("failed %s" % str(e).replace("\n", " ")[:200])
        return 1
    finally:
        try:
            pygame.quit()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
