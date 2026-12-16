#!/bin/bash
# Install or update the arcade web panel on a RetroPie machine. Run it on the machine itself, in a copy of
# this project:
#
#     git clone <this project's address> Retropie-Web && cd Retropie-Web && sudo ./install.sh
#
# Running it again updates the panel; its accounts, appearance, cabinet layout and settings stay.
#
#   --yes        take the default answer to every question (for scripts)
#   --no-menu    do not add "Web Panel" to the RetroPie menu
#   --uninstall  stop and remove the panel (accounts and settings stay; add --purge to remove those too)
set -euo pipefail

MEDIAMTX_VERSION=v1.22.1        # the versions this panel was tested with
CADDY_VERSION=2.11.9            # (only downloaded where the system has no caddy package)

YES=0; MENU=1; UNINSTALL=0; PURGE=0
for a in "$@"; do
  case "$a" in
    --yes|-y)    YES=1 ;;
    --no-menu)   MENU=0 ;;
    --uninstall) UNINSTALL=1 ;;
    --purge)     PURGE=1 ;;
    --help|-h)   sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)           echo "unknown option: $a (see --help)" >&2; exit 2 ;;
  esac
done
[ "$(id -u)" -eq 0 ] || exec sudo "$0" "$@"

HERE=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
PI="$HERE/pi"
STATE=/var/lib/arcade-panel
CONFIGS=/opt/retropie/configs
GAMELIST=$CONFIGS/all/emulationstation/gamelists/retropie/gamelist.xml
export DEBIAN_FRONTEND=noninteractive
APT_OPTS=(-y -q -o Dpkg::Options::=--force-confold)

say()  { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\033[33m!!  %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[31mxx  %s\033[0m\n' "$*" >&2; exit 1; }
ask() {          # ask "question" y|n  -> success for yes
  local answer hint="[y/N]"
  [ "$2" = y ] && hint="[Y/n]"
  if [ "$YES" = 1 ] || ! { : </dev/tty; } 2>/dev/null; then
    note "$1 $hint ${2} (default)"
    [ "$2" = y ]; return
  fi
  read -r -p "    $1 $hint " answer </dev/tty || answer=""
  answer=${answer:-$2}
  [[ "$answer" =~ ^[Yy] ]]
}
backup_once() { [ -e "$1" ] && [ ! -e "$1.before-arcade-panel" ] && cp -p "$1" "$1.before-arcade-panel"; return 0; }
systemd_up() { [ -d /run/systemd/system ]; }

# ---------------------------------------------------------------------------------------------- checks
[ -d "$PI/opt/arcade-panel" ] || die "Run this from the project folder (no pi/opt/arcade-panel next to $0)."
[ -d "$CONFIGS/all" ] || die "RetroPie does not seem to be installed here ($CONFIGS/all is missing)."
RP_USER=${ARCADE_USER:-$(stat -c %U "$CONFIGS/all")}
RP_GROUP=$(id -gn "$RP_USER")
RP_HOME=$(getent passwd "$RP_USER" | cut -d: -f6)
case "$(dpkg --print-architecture)" in
  armhf) ARCH=armv7 ;;
  arm64) ARCH=arm64 ;;
  amd64) ARCH=amd64 ;;
  *)     die "Unsupported architecture: $(dpkg --print-architecture)" ;;
esac
# shellcheck disable=SC1091
. /etc/os-release

# ---------------------------------------------------------------------------------------------- uninstall
uninstall() {
  say "Removing the arcade web panel"
  if systemd_up; then
    systemctl disable --now -q arcade-control arcade-capture mediamtx arcade-firewall wifi-keepalive 2>/dev/null || true
  fi
  if [ -e "$STATE/caddy-installed-by-panel" ]; then
    systemd_up && systemctl disable --now -q caddy 2>/dev/null || true
    rm -f /usr/local/bin/caddy /etc/systemd/system/caddy.service /etc/caddy/Caddyfile "$STATE/caddy-installed-by-panel"
    rmdir /etc/caddy 2>/dev/null || true
  elif [ -e /etc/caddy/Caddyfile.before-arcade-panel ]; then
    mv /etc/caddy/Caddyfile.before-arcade-panel /etc/caddy/Caddyfile
    systemd_up && systemctl try-restart caddy 2>/dev/null || true
  fi
  rm -rf /opt/arcade-panel /etc/mediamtx /etc/systemd/system/mediamtx.service.d
  [ -e "$STATE/mediamtx-installed-by-panel" ] && rm -rf /opt/mediamtx "$STATE/mediamtx-installed-by-panel"
  rm -f /usr/local/bin/arcade-capture.sh /usr/local/bin/arcade-capture-run.sh /usr/local/bin/arcade-panel-passwd \
        /usr/local/bin/wifi-keepalive.sh /usr/local/sbin/arcade-firewall.sh /etc/default/arcade-panel.example \
        /etc/systemd/system/{arcade-control,arcade-capture,arcade-firewall,mediamtx,wifi-keepalive}.service \
        /etc/sudoers.d/arcade-panel "$RP_HOME/RetroPie/retropiemenu/webpanel.sh"
  [ -f "$GAMELIST" ] && python3 - "$GAMELIST" <<'EOF'
import sys, xml.etree.ElementTree as ET
path = sys.argv[1]; tree = ET.parse(path); root = tree.getroot()
for g in root.findall("game"):
    if g.findtext("path") == "./webpanel.sh":
        root.remove(g)
tree.write(path, encoding="utf-8", xml_declaration=True)
EOF
  systemd_up && systemctl daemon-reload
  if [ "$PURGE" = 1 ]; then
    rm -rf /etc/arcade-panel "$STATE"
    note "accounts, appearance and settings removed too"
  else
    note "kept: accounts (/etc/arcade-panel) and appearance, layout and backups ($STATE); --purge removes them"
  fi
  note "kept: the installed packages, and RetroArch's network-control settings"
  exit 0
}
[ "$UNINSTALL" = 1 ] && uninstall

echo "Arcade web panel: installing for RetroPie user '$RP_USER' ($PRETTY_NAME, $ARCH)"
mkdir -p "$STATE"
REBOOT=0; ADMIN_CREATED=0; SOUND=""

# ---------------------------------------------------------------------------------------------- packages
say "Packages"
if [ "${VERSION_CODENAME:-}" = buster ] && grep -rqs "raspbian.raspberrypi.org" /etc/apt/sources.list /etc/apt/sources.list.d/ \
   && ! curl -fsI --max-time 20 http://raspbian.raspberrypi.org/raspbian/dists/buster/Release >/dev/null 2>&1; then
  note "Raspbian 10 (buster) has moved to legacy.raspbian.org: pointing apt there (old files kept as *.before-arcade-panel)"
  for f in /etc/apt/sources.list /etc/apt/sources.list.d/*.list; do
    if grep -qs "raspbian.raspberrypi.org" "$f"; then
      backup_once "$f"
      sed -i 's#raspbian.raspberrypi.org/raspbian#legacy.raspbian.org/raspbian#g' "$f"
    fi
  done
fi
apt-get update -q >/tmp/arcade-panel-apt.log 2>&1 || { tail -5 /tmp/arcade-panel-apt.log; warn "apt-get update reported problems (above)"; }
PKGS=(ffmpeg python3 python3-aiohttp python3-evdev python3-bcrypt iptables curl ca-certificates dialog qrencode)
note "installing: ${PKGS[*]}"
apt-get install "${APT_OPTS[@]}" --no-install-recommends "${PKGS[@]}" >>/tmp/arcade-panel-apt.log 2>&1 \
  || { tail -15 /tmp/arcade-panel-apt.log; die "Installing packages failed (log: /tmp/arcade-panel-apt.log)."; }

# sound in the stream needs a sound server (PipeWire or PulseAudio); RetroPie's own images run plain ALSA
if dpkg -s pipewire-pulse >/dev/null 2>&1; then
  SOUND=pipewire
elif dpkg -s pulseaudio >/dev/null 2>&1; then
  SOUND=pulseaudio
else
  note "Sound in the stream needs a sound server. RetroPie leaves PulseAudio out on purpose, because it costs"
  note "some performance; without it the stream shows the picture only (the speaker volume control still works)."
  if ask "Install PulseAudio for sound in the stream?" n; then
    apt-get install "${APT_OPTS[@]}" pulseaudio pulseaudio-utils >>/tmp/arcade-panel-apt.log 2>&1 \
      || die "Installing PulseAudio failed (log: /tmp/arcade-panel-apt.log)."
    SOUND=pulseaudio
    if [ -d "/run/user/$(id -u "$RP_USER")" ]; then     # switch it on the way RetroPie's audio settings do
      sudo -u "$RP_USER" XDG_RUNTIME_DIR="/run/user/$(id -u "$RP_USER")" systemctl --user unmask pulseaudio.socket 2>/dev/null || true
      sudo -u "$RP_USER" XDG_RUNTIME_DIR="/run/user/$(id -u "$RP_USER")" systemctl --user start pulseaudio.service 2>/dev/null || true
    fi
  else
    SOUND=none
  fi
fi

# Caddy: the web server in front of the panel (sign-in check, pages, stream)
if command -v caddy >/dev/null 2>&1; then
  note "Caddy $(caddy version 2>/dev/null | cut -d' ' -f1) is already installed"
elif apt-cache policy caddy 2>/dev/null | grep -q 'Candidate: [0-9]'; then
  note "installing caddy"
  apt-get install "${APT_OPTS[@]}" caddy >>/tmp/arcade-panel-apt.log 2>&1 || die "Installing Caddy failed."
else
  note "no caddy package here: installing Caddy $CADDY_VERSION from its official release"
  tmp=$(mktemp -d)
  f="caddy_${CADDY_VERSION}_linux_${ARCH}.tar.gz"
  base="https://github.com/caddyserver/caddy/releases/download/v$CADDY_VERSION"
  curl -fsSL -o "$tmp/$f" "$base/$f" && curl -fsSL -o "$tmp/sums" "$base/caddy_${CADDY_VERSION}_checksums.txt" \
    || die "Downloading Caddy failed."
  (cd "$tmp" && grep -E "[[:space:]][*]?$f\$" sums | sha512sum -c --quiet -) || die "The Caddy download does not match its checksum."
  tar -xzf "$tmp/$f" -C "$tmp" caddy && install -m 755 "$tmp/caddy" /usr/local/bin/caddy
  rm -rf "$tmp"
  getent group caddy >/dev/null || groupadd --system caddy
  getent passwd caddy >/dev/null || useradd --system --gid caddy --home-dir /var/lib/caddy --create-home --shell /usr/sbin/nologin caddy
  cat > /etc/systemd/system/caddy.service <<'EOF'
# Installed by the arcade web panel (this system has no caddy package).
[Unit]
Description=Caddy web server (arcade web panel)
After=network-online.target
Wants=network-online.target

[Service]
User=caddy
Group=caddy
ExecStart=/usr/local/bin/caddy run --environ --config /etc/caddy/Caddyfile
TimeoutStopSec=5s
LimitNOFILE=1048576
PrivateTmp=true
ProtectSystem=full
AmbientCapabilities=CAP_NET_BIND_SERVICE

[Install]
WantedBy=multi-user.target
EOF
  touch "$STATE/caddy-installed-by-panel"
fi

# MediaMTX: serves the stream to browsers (WebRTC and HLS)
if [ -x /opt/mediamtx/mediamtx ]; then
  note "MediaMTX $(/opt/mediamtx/mediamtx --version 2>/dev/null) is already installed"
else
  note "installing MediaMTX $MEDIAMTX_VERSION from its official release"
  tmp=$(mktemp -d)
  f="mediamtx_${MEDIAMTX_VERSION}_linux_${ARCH}.tar.gz"
  base="https://github.com/bluenviron/mediamtx/releases/download/$MEDIAMTX_VERSION"
  curl -fsSL -o "$tmp/$f" "$base/$f" && curl -fsSL -o "$tmp/sums" "$base/checksums.sha256" \
    || die "Downloading MediaMTX failed."
  (cd "$tmp" && grep -E "[[:space:]][*]?$f\$" sums | sha256sum -c --quiet -) || die "The MediaMTX download does not match its checksum."
  mkdir -p /opt/mediamtx && tar -xzf "$tmp/$f" -C /opt/mediamtx mediamtx
  rm -rf "$tmp"
  touch "$STATE/mediamtx-installed-by-panel"
fi

# ---------------------------------------------------------------------------------------------- files
say "Panel files"
backup_once /etc/caddy/Caddyfile
backup_once /etc/mediamtx/mediamtx.yml
n=0
while IFS= read -r -d '' src; do
  rel=${src#"$PI/"}
  case "$rel" in
    home/pi/pad.py) continue ;;                            # a developer's test tool
    home/pi/.config/wireplumber/*)                         # PipeWire's headphone-jack volume setting
      dpkg -s wireplumber >/dev/null 2>&1 || continue
      dst="$RP_HOME/${rel#home/pi/}"
      install -D -m 644 -o "$RP_USER" -g "$RP_GROUP" "$src" "$dst"; n=$((n + 1)); continue ;;
    home/*) continue ;;
    opt/arcade-panel/control.py|opt/arcade-panel/menu/arcade-panel-menu|opt/arcade-panel/menu/*.sh|usr/local/bin/*|usr/local/sbin/*)
      mode=755 ;;
    *) mode=644 ;;
  esac
  install -D -m "$mode" -o root -g root "$src" "/$rel"
  n=$((n + 1))
done < <(find "$PI" -type f ! -path '*/__pycache__/*' ! -name '*.pyc' -print0 | sort -z)
note "$n files installed (/opt/arcade-panel, /usr/local, /etc/systemd/system, /etc/caddy, /etc/mediamtx)"
mkdir -p /etc/arcade-panel

# the stream hook (run by MediaMTX as the RetroPie user) starts / stops the screen capture, and the RetroPie
# menu entry manages the accounts: both through sudo, for exactly these commands
cat > /etc/sudoers.d/arcade-panel.new <<EOF
# arcade web panel: the stream hook starts and stops the screen capture; "Web Panel" in the RetroPie menu
$RP_USER ALL=(root) NOPASSWD: /bin/systemctl start arcade-capture.service, /bin/systemctl stop arcade-capture.service, \\
  /usr/bin/systemctl start arcade-capture.service, /usr/bin/systemctl stop arcade-capture.service, \\
  /opt/arcade-panel/menu/arcade-panel-menu
EOF
chmod 440 /etc/sudoers.d/arcade-panel.new
visudo -cqf /etc/sudoers.d/arcade-panel.new && mv /etc/sudoers.d/arcade-panel.new /etc/sudoers.d/arcade-panel \
  || { rm -f /etc/sudoers.d/arcade-panel.new; die "The sudo rule did not validate."; }
if [ "$RP_USER" != pi ]; then             # mediamtx.service says User=pi, RetroPie's usual user
  mkdir -p /etc/systemd/system/mediamtx.service.d
  printf '[Service]\nUser=%s\n' "$RP_USER" > /etc/systemd/system/mediamtx.service.d/user.conf
else
  rm -rf /etc/systemd/system/mediamtx.service.d
fi

# ---------------------------------------------------------------------------------------------- RetroPie
say "RetroPie settings"
# in-game buttons and players 1 / 2 from the browser: RetroArch's network commands and network pads
# (arcade-firewall keeps these ports to the machine itself)
python3 - "$CONFIGS" <<'EOF'
import glob, os, re, shutil, sys
configs = sys.argv[1]
want = {"network_cmd_enable": "true", "network_remote_enable": "true",
        "network_remote_enable_user_p1": "true", "network_remote_enable_user_p2": "true"}
main = os.path.join(configs, "all", "retroarch.cfg")
files = [main] + sorted(f for f in glob.glob(os.path.join(configs, "*", "retroarch.cfg"))
                        if f != main and "network_cmd_enable" in open(f, errors="replace").read())
changed = []
for path in files:
    if not os.path.isfile(path):
        continue
    text = open(path, errors="replace").read()
    new = text
    for key, value in want.items():
        line = f'{key} = "{value}"'
        live = re.compile(rf"^[ \t]*{key}[ \t]*=.*$", re.M)
        commented = re.compile(rf"^[ \t]*#[ \t]*{key}[ \t]*=.*$", re.M)
        if live.search(new):
            new = live.sub(line, new, count=1)
        elif commented.search(new):
            new = commented.sub(line, new, count=1)
        else:
            new = new.rstrip("\n") + "\n" + line + "\n"
    if new != text:
        if not os.path.exists(path + ".before-arcade-panel"):
            shutil.copy2(path, path + ".before-arcade-panel")
        st = os.stat(path)
        with open(path, "w") as f:
            f.write(new)
        os.chown(path, st.st_uid, st.st_gid)
        changed.append(os.path.relpath(path, configs))
print("    RetroArch network control: " + (", ".join(changed) + " updated" if changed else "already on"))
EOF
# the web controller in EmulationStation: it copies a controller ES knows; with none, it gets its own config
python3 /opt/arcade-panel/control.py --add-es-config | sed 's/^/    /'

# the stream grabs the screen through the full KMS display driver (Raspberry Pi 4 / 400)
for CONFIG_TXT in /boot/firmware/config.txt /boot/config.txt; do [ -f "$CONFIG_TXT" ] && break; done
if [ -f "$CONFIG_TXT" ] && grep -qE '^[[:space:]]*dtoverlay=vc4-fkms-v3d' "$CONFIG_TXT"; then
  note "The stream captures the screen through the full KMS display driver (vc4-kms-v3d); this Pi uses the"
  note "older fake-KMS one (vc4-fkms-v3d), with which the capture is untested."
  if ask "Switch to the full KMS driver? (after a reboot; the old file is kept as $CONFIG_TXT.before-arcade-panel)" y; then
    backup_once "$CONFIG_TXT"
    sed -i -E 's/^([[:space:]]*dtoverlay=vc4-)fkms-v3d/\1kms-v3d/' "$CONFIG_TXT"
    REBOOT=1
  fi
fi

# ---------------------------------------------------------------------------------------------- accounts
say "Accounts"
COUNT=$(python3 -c 'import sys; sys.path.insert(0, "/opt/arcade-panel"); import accounts; print(len(accounts.read()))')
if [ "$COUNT" = 0 ]; then
  /usr/local/bin/arcade-panel-passwd --default-admin | sed 's/^/    /'
  ADMIN_CREATED=1
else
  note "keeping the existing accounts: $(/usr/local/bin/arcade-panel-passwd --list | awk '{print $1}' | paste -sd' ')"
fi

# ---------------------------------------------------------------------------------------------- menu entry
if [ "$MENU" = 1 ]; then
  say "RetroPie menu"
  MENU_DIR="$RP_HOME/RetroPie/retropiemenu"
  if [ -d "$MENU_DIR" ]; then
    install -m 755 -o "$RP_USER" -g "$RP_GROUP" "$PI/opt/arcade-panel/menu/webpanel.sh" "$MENU_DIR/webpanel.sh"
    mkdir -p "$(dirname "$GAMELIST")"
    python3 - "$GAMELIST" <<'EOF'
import os, sys, xml.etree.ElementTree as ET
path = sys.argv[1]
if os.path.exists(path):
    tree = ET.parse(path)
else:
    tree = ET.ElementTree(ET.Element("gameList"))
root = tree.getroot()
game = next((g for g in root.findall("game") if g.findtext("path") == "./webpanel.sh"), None)
if game is None:
    game = ET.SubElement(root, "game")
for tag, text in (("path", "./webpanel.sh"), ("name", "Web Panel"),
                  ("desc", "Play and watch the arcade from a browser: show the panel's address (with a QR code), "
                           "manage its users and roles, restart the panel or its video stream."),
                  ("image", "/opt/arcade-panel/menu/webpanel.svg")):
    el = game.find(tag)
    if el is None:
        el = ET.SubElement(game, tag)
    el.text = text
st = os.stat(path) if os.path.exists(path) else None
tree.write(path, encoding="utf-8", xml_declaration=True)
if st:
    os.chown(path, st.st_uid, st.st_gid)
EOF
    [ -e "$GAMELIST" ] && chown "$RP_USER:$RP_GROUP" "$GAMELIST"
    note "\"Web Panel\" added to the RetroPie menu (shows after EmulationStation restarts)"
  else
    warn "No RetroPie menu folder ($MENU_DIR): skipped the menu entry."
  fi
fi

# ---------------------------------------------------------------------------------------------- services
say "Services"
if systemd_up; then
  systemctl daemon-reload
  systemctl enable -q mediamtx arcade-control arcade-firewall caddy
  systemctl restart arcade-firewall mediamtx arcade-control
  systemctl restart caddy                    # last: its sign-in check asks arcade-control
  if ip route show default 2>/dev/null | grep -q " dev wlan"; then
    systemctl enable -q --now wifi-keepalive && note "on Wi-Fi: wifi-keepalive keeps the radio awake (lower delay)"
  fi
  for u in arcade-control mediamtx caddy; do note "$u: $(systemctl is-active "$u")"; done
else
  warn "systemd is not running here (a container?): the services were installed but not started."
fi

# ---------------------------------------------------------------------------------------------- done
say "Done"
IP=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9.]+$' | grep -v '^172\.17\.' | head -1 || true)
note "Open the panel in a browser:  http://$(hostname).local/${IP:+   or   http://$IP/}"
[ "$ADMIN_CREATED" = 1 ] && note 'Sign in as "admin" with the password "admin"; you will be asked to choose your own.'
[ "$SOUND" = none ] && note "The stream has no sound (no sound server); run this again to add PulseAudio for it."
[ "$REBOOT" = 1 ] && note "Reboot for the display driver change: sudo reboot"
[ "$MENU" = 1 ] && note "In EmulationStation: Start > Quit > Restart EmulationStation shows Web Panel in the RetroPie menu."
exit 0
