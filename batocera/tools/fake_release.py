"""A release of the working tree, for testing updates on a test machine: made the way a real one is (git archive),
from the files git would put in the ZIP (tracked and new ones, without those marked export-ignore), with VERSION set
to the given tag.

  python fake_release.py OUT_DIR TAG [--base-url URL] [--break control|install] [--pause SECONDS]

Writes OUT_DIR/RetroPie-Web-TAG.zip and OUT_DIR/latest.json, which answers like GitHub's releases/latest (its
download address is BASE_URL/RetroPie-Web-TAG.zip; default base http://127.0.0.1:8765). Serve OUT_DIR on the test
machine (python3 -m http.server 8765 --bind 127.0.0.1) and point the panel at it with
ARCADE_RELEASES_URL=BASE_URL/latest.json in its settings file (Batocera: state/settings; then restart the panel).
  --break control   the release's control.py ends at once: the panel does not answer after the update, which
                    must then be undone by itself
  --break install   the release's installer stops with an error after replacing the panel's files (likewise)
  --pause SECONDS   the release's installer waits that long after replacing the panel's files (to cut the power
                    in the middle of an update)
Only the Batocera installer is changed by --break install and --pause."""
import argparse
import hashlib
import json
import os
import subprocess
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MARK = 'step 68 "Batocera settings"'      # batocera/install.sh: right after the panel's files are replaced


def git(*args, stdin=None):
    return subprocess.run(["git", "-C", REPO, *args], input=stdin, stdout=subprocess.PIPE, check=True).stdout


def release_files():
    names = [n for n in git("ls-files", "-z", "--cached", "--others", "--exclude-standard").decode().split("\0") if n]
    names = sorted(set(n for n in names if os.path.isfile(os.path.join(REPO, n))))
    out = git("check-attr", "-z", "export-ignore", "--stdin", stdin="\0".join(names).encode()).decode().split("\0")
    ignored = {out[i] for i in range(0, len(out) - 2, 3) if out[i + 2] == "set"}
    return [n for n in names if n not in ignored]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("out")
    ap.add_argument("tag")
    ap.add_argument("--base-url", default="http://127.0.0.1:8765")
    ap.add_argument("--break", dest="broken", choices=("control", "install"))
    ap.add_argument("--pause", type=int, default=0)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    top = "RetroPie-Web-%s/" % a.tag
    name = "RetroPie-Web-%s.zip" % a.tag
    path = os.path.join(a.out, name)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n in release_files():
            with open(os.path.join(REPO, n), "rb") as f:
                data = f.read()
            if n == "pi/opt/arcade-panel/VERSION":
                data = (a.tag + "\n").encode()
            elif n == "pi/opt/arcade-panel/control.py" and a.broken == "control":
                data = b"raise SystemExit('broken on purpose (fake_release.py --break control)')\n" + data
            elif n == "batocera/install.sh" and (a.broken == "install" or a.pause):
                text = data.decode()
                assert MARK in text, "batocera/install.sh changed: fake_release.py cannot find where to change it"
                extra = ""
                if a.pause:
                    extra += 'note "fake_release.py: waiting %d s (cut the power now)"; sleep %d\n' % (a.pause, a.pause)
                if a.broken == "install":
                    extra += 'die "broken on purpose (fake_release.py --break install)"\n'
                data = text.replace(MARK, extra + MARK, 1).encode()
            info = zipfile.ZipInfo(top + n, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100755 if data[:2] == b"#!" else 0o100644) << 16
            z.writestr(info, data)
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    latest = {"tag_name": a.tag, "name": a.tag, "html_url": a.base_url + "/",
              "body": "A test release of the working tree (batocera/tools/fake_release.py)."
                      + (" Broken on purpose: %s." % a.broken if a.broken else ""),
              "assets": [{"name": name, "browser_download_url": "%s/%s" % (a.base_url, name),
                          "digest": "sha256:" + digest, "size": os.path.getsize(path)}]}
    with open(os.path.join(a.out, "latest.json"), "w") as f:
        json.dump(latest, f, indent=1)
    print("%s (%d bytes, sha256 %s) and latest.json in %s" % (name, os.path.getsize(path), digest, a.out))


if __name__ == "__main__":
    main()
