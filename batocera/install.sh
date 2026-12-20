#!/bin/bash
# Install or update the arcade web panel on Batocera (44 or later: PC, Raspberry Pi 3, 4 and 5).
#
# The top-level install.sh hands over to this one on a Batocera machine, and the installers on a PC send the
# panel over SSH and run it there (as root: Batocera has no other user and no sudo). The panel's own updates
# (Admin Panel > System) run it too. It needs the internet: Caddy, MediaMTX and a bcrypt module are downloaded
# and checked against their published checksums.
#
# Everything goes into /userdata/system/retropie-web (the rest of Batocera's disk is rebuilt at every start), plus
# the service script /userdata/system/services/retropie_web and the "Web Panel" entry in Ports.
# Running it again updates the panel; its accounts, appearance, cabinet layout and settings stay.
#
#   --yes          take the default answer to every question
#   --no-menu      do not add "Web Panel" to Batocera's Ports
#   --uninstall    stop and remove the panel (accounts and settings stay; add --purge to remove those too)
#   --here, --with-sound, --no-sound and the PC installers' options are accepted and change nothing here
set -euo pipefail

ARGS=("$@")
umask 022                                     # (Batocera's SSH sessions have 077)
YES=0; MENU=1; UNINSTALL=0; PURGE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --yes|-y)     YES=1 ;;
    --no-menu)    MENU=0 ;;
    --uninstall)  UNINSTALL=1 ;;
    --purge)      PURGE=1 ;;
    --here|--with-sound|--no-sound|--batocera|--no-browser) ;;
    --arcade|--user|--port|--key|--sd-card) shift ;;
    --help|-h)    sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
    *)            echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done

TOP=$(cd "$(dirname "$0")/.." && pwd)          # the release: install.sh, pi/ and batocera/
BASE=/userdata/system/retropie-web
STATE=$BASE/state
SNAP=$STATE/rollback
SERVICE_FILE=/userdata/system/services/retropie_web
PORTS=/userdata/roms/ports
ENTRY="$PORTS/Web Panel.sh"
ES=http://127.0.0.1:1234                      # EmulationStation's own web API (this machine only)
LOG=/tmp/retropie-web-install.log

if [ -t 1 ]; then B=$'\033[1m' Y=$'\033[33m' R=$'\033[31m' N=$'\033[0m'; else B="" Y="" R="" N=""; fi
say()  { printf '\n%s==> %s%s\n' "$B" "$*" "$N"; }
note() { printf '    %s\n' "$*"; }
# Progress for the System page: with ARCADE_PANEL_PROGRESS set to a file, each step writes "PERCENT<tab>WHAT"
# there (update.py reads it), as the RetroPie installer does.
progress() {
  [ -n "${ARCADE_PANEL_PROGRESS:-}" ] || return 0
  { printf '%s\t%s\n' "$1" "$2" > "$ARCADE_PANEL_PROGRESS.part" && mv -f "$ARCADE_PANEL_PROGRESS.part" "$ARCADE_PANEL_PROGRESS"; } 2>/dev/null || true
}
step() { say "$2"; progress "$1" "$2"; }
warn() { printf '%s!!  %s%s\n' "$Y" "$*" "$N" >&2; }
die()  { printf '%sxx  %s%s\n' "$R" "$*" "$N" >&2; exit 1; }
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

es_code() { curl -s -o /dev/null -m "${2:-3}" -w '%{http_code}' "$ES$1" 2>/dev/null || true; }
game_running() { [ "$(es_code /runningGame)" = 200 ]; }
# the "game" is the panel's own menu in Ports (an update, Put back or Repair started there), or the progress screen of
# an install from the boot drive (bin/sd-card.sh, which reads the game lists again after it): its settings may change
CARD_SCREEN=/userdata/roms/pygame/retropie-web-install.pygame
menu_running() { curl -s -m 3 "$ES/runningGame" 2>/dev/null | grep -qF -e "$PORTS/Web Panel.sh" -e "$CARD_SCREEN"; }

# ---------------------------------------------------------------------------------------------- checks
[ "$(id -u)" -eq 0 ] || die "Run this as root (Batocera's SSH user)."
[ -f /usr/share/batocera/batocera.version ] || die "This is not Batocera (/usr/share/batocera/batocera.version is missing)."
[ -f "$TOP/pi/opt/arcade-panel/control.py" ] && [ -f "$TOP/batocera/files.map" ] \
  || die "Run this from the unpacked project folder (pi/ and batocera/ next to each other)."
BATOCERA=$(cut -d' ' -f1 /usr/share/batocera/batocera.version)
BOARD=$(cat /usr/share/batocera/batocera.arch 2>/dev/null || cat /boot/boot/batocera.board 2>/dev/null || echo unknown)

# ---------------------------------------------------------------------------------------------- uninstall
# batocera.conf keys the panel sets; the values they had before are kept in state/batocera-conf.before
NET_KEYS="global.retroarch.network_cmd_enable global.retroarch.network_remote_enable
          global.retroarch.network_remote_enable_user_p1 global.retroarch.network_remote_enable_user_p2
          global.retroarch.network_remote_enable_user_p3 global.retroarch.network_remote_enable_user_p4
          global.retroarch.network_remote_enable_user_p5 global.retroarch.network_remote_enable_user_p6
          global.retroarch.network_remote_enable_user_p7 global.retroarch.network_remote_enable_user_p8"
CONF_BEFORE=$STATE/batocera-conf.before

# /boot/boot-custom.sh: Batocera runs it first thing at every boot ("start"), before /userdata is mounted and before
# Samba starts, and keeps it through upgrades. The panel's block in it hides the panel's files from the network share
# (bin/samba-hide.sh, copied in whole: /userdata is not there yet), so they are never shared, not even for the seconds
# until the panel's service starts or when that service is switched off. With that service switched off, it also
# switches RetroArch's network ports off once /userdata is mounted (retropie-web boot); switched on, it mutes the
# speakers again then if they were muted. Other contents of the file stay.
BOOT_HOOK=/boot/boot-custom.sh
HOOK_BEGIN="# >>> retropie-web: hide the web panel's files from the network share, before Samba starts >>>"
HOOK_END="# <<< retropie-web <<<"
boot_rw() { mount -o remount,rw /boot 2>/dev/null; }
boot_ro() { sync; mount -o remount,ro /boot 2>/dev/null || true; }
hook_strip() {   # the file without the panel's block
  [ -f "$BOOT_HOOK" ] || return 0
  awk -v b="$HOOK_BEGIN" -v e="$HOOK_END" '$0 == b {skip = 1} !skip {print} $0 == e {skip = 0}' "$BOOT_HOOK"
}
boot_hook_install() {
  local new
  new=$(mktemp) || return 1
  { if [ -s "$BOOT_HOOK" ]; then hook_strip; else echo '#!/bin/bash'; fi
    echo "$HOOK_BEGIN"
    echo 'if [ "$1" = start ]; then'
    echo "bash -s hide <<'RETROPIE_WEB_SAMBA_HIDE'"
    cat "$BASE/bin/samba-hide.sh"
    echo 'RETROPIE_WEB_SAMBA_HIDE'
    # once /userdata is mounted (later in the boot: this waits in the background), retropie-web boot switches
    # RetroArch's network ports off if the panel's service is switched off, and mutes the speakers again if they
    # were muted (looked for every 0.2 s: Batocera's start-up video with its sound starts about a second later)
    echo '( for i in $(seq 1 900); do [ -f /userdata/system/batocera.conf ] && break; sleep 0.2; done'
    echo "  [ -f $BASE/bin/retropie-web ] && bash $BASE/bin/retropie-web boot ) </dev/null >/dev/null 2>&1 &"
    echo 'fi'
    echo "$HOOK_END"; } > "$new"
  if cmp -s "$new" "$BOOT_HOOK"; then rm -f "$new"; return 0; fi
  boot_rw || { rm -f "$new"; warn "Could not write $BOOT_HOOK (the boot partition stays read-only): the panel's files are hidden from the network share from the start of its service on."; return 0; }
  cp -f "$new" "$BOOT_HOOK.arcade-new" && mv -f "$BOOT_HOOK.arcade-new" "$BOOT_HOOK"
  rm -f "$new"
  boot_ro
  note "the panel's files are hidden from the network share from the start of every boot ($BOOT_HOOK)"
}
boot_hook_remove() {
  [ -f "$BOOT_HOOK" ] && grep -qxF "$HOOK_BEGIN" "$BOOT_HOOK" || return 0
  local rest
  rest=$(hook_strip)
  boot_rw || { warn "Could not change $BOOT_HOOK (read-only): remove the block between the retropie-web lines by hand."; return 0; }
  if [ -z "$(printf '%s\n' "$rest" | grep -v -E '^#!|^[[:space:]]*$')" ]; then
    rm -f "$BOOT_HOOK"                    # nothing but the panel's block was in it
  else
    printf '%s\n' "$rest" > "$BOOT_HOOK.arcade-new" && mv -f "$BOOT_HOOK.arcade-new" "$BOOT_HOOK"
  fi
  boot_ro
}

# >>> game hook (settings per controller type, button combinations) >>>
# batocera/scripts/retropie_web, run by Batocera's launcher before and after every game (installed further down)
GAME_HOOK=/userdata/system/scripts/retropie_web
# the cabinet page's settings per controller type (bat_input.TYPES_FILE); the hook applies them in games
TYPES_DIR=/userdata/system/configs/retropie-web
game_hook_remove() {
  # what the hook wrote for a game that is still running (or was when the machine went down) goes first
  if [ -e "$STATE/game-layer.json" ] && [ -f "$BASE/app/bat_layer.py" ]; then
    STATE_DIRECTORY=$STATE python3 -E -s "$BASE/app/bat_layer.py" end >/dev/null 2>&1 || true
  fi
  rm -f "$GAME_HOOK" "$GAME_HOOK.arcade-new"
  rmdir "${GAME_HOOK%/*}" 2>/dev/null || true                    # only if nothing else is in it
  # a panel stopped during a game with combinations leaves its copies mounted over the controllers' device files
  awk '$5 ~ /^\/dev\/input\/event[0-9]+$/ {print $5}' /proc/self/mountinfo | while read -r m; do umount -l "$m" 2>/dev/null; done
  rm -f "$STATE/takeover.json"
}
# <<< game hook <<<

uninstall() {
  say "Removing the arcade web panel"
  if [ -d "$STATE" ]; then
    exec 9>>"$STATE/install.lock"
    flock -n 9 || die "An install or update of the web panel is running: try again when it is done."
  fi
  if [ -f "$BASE/bin/retropie-web" ]; then bash "$BASE/bin/retropie-web" stop || true; fi
  batocera-services disable retropie_web 2>/dev/null || true
  rm -f "$SERVICE_FILE"
  rmdir /userdata/system/services 2>/dev/null || true             # only if nothing else is in it
  [ -f "$BASE/bin/retropie-web" ] && bash "$BASE/bin/retropie-web" samba-unhide
  boot_hook_remove
  game_hook_remove                                                # (game hook block above)
  # the firewall rules stay while the panel is only stopped (see retropie-web stop): now they go
  [ -f "$BASE/bin/arcade-firewall.sh" ] && bash "$BASE/bin/arcade-firewall.sh" stop >/dev/null 2>&1
  [ "$(readlink /usr/bin/arcade-panel-passwd 2>/dev/null)" = "$BASE/bin/arcade-panel-passwd" ] && rm -f /usr/bin/arcade-panel-passwd
  # the progress screen of an install from the boot drive and its hidden entry in Pygame, if one was cut off
  # (bin/sd-card.sh removes them itself when done)
  { bash "$TOP/batocera/bin/sd-card.sh" clean uninstall 2>&1 || true; } | sed 's/^/    /'
  # the Ports entry
  if [ -e "$ENTRY" ]; then
    rm -f "$ENTRY" "$ENTRY.keys"
    [ -f "$PORTS/gamelist.xml" ] && python3 -I - "$PORTS/gamelist.xml" <<'EOF'
import os, sys, xml.etree.ElementTree as ET
path = sys.argv[1]; tree = ET.parse(path); root = tree.getroot()
gone = [g for g in root.findall("game") if g.findtext("path") in ("./Web Panel.sh", "/userdata/roms/ports/Web Panel.sh")]
for g in gone:
    root.remove(g)
if not root.findall("game"):
    os.remove(path)                     # nothing else in it: the panel's install made it
elif gone:
    tree.write(path, encoding="utf-8", xml_declaration=True)
EOF
    rm -f "/userdata/system/configs/emulationstation/recovery/ports/Web Panel.xml"
    if [ "$(es_code /caps)" = 200 ] && ! game_running; then es_code /reloadgames 60 >/dev/null; fi
    note "\"Web Panel\" removed from Ports"
  fi
  # batocera.conf: what the panel changed goes back. A key that was not set before gets RetroArch's own default
  # (false) for the network switches, as RetroArch would keep the panel's value otherwise.
  if [ -f "$CONF_BEFORE" ]; then
    local key how value
    while IFS=$'\t' read -r key how value; do
      [ -n "$key" ] || continue
      if [ "$how" = set ]; then
        batocera-settings-set "$key" "$value"
      else
        case " $(echo $NET_KEYS) " in
          *" $key "*) batocera-settings-set "$key" false ;;
          *) sed -i "/^$(printf '%s' "$key" | sed 's/[.]/\\./g')=/d" /userdata/system/batocera.conf ;;
        esac
      fi
    done < "$CONF_BEFORE"
    rm -f "$CONF_BEFORE"
    note "batocera.conf: RetroArch's network control and the PlayStation controller type are as before"
  fi
  rm -rf "$BASE/app" "$BASE/app.new" "$BASE/app.old" "$BASE/bin" "$BASE/etc" "$BASE/etc.new" "$BASE/etc.old" \
         "$BASE/lib" "$BASE/lib.new" "$BASE/.download" "$BASE/.restore" \
         "$SNAP" "$SNAP.kept" "$SNAP.new" "$STATE/installed" "$STATE/installed.new" "$STATE/update" "$STATE"/update.* \
         "$STATE/install.lock" /var/run/retropie-web \
         "$BASE/card" "$BASE/card.new" "$BASE/card-tries" "$BASE/card-pygame-list" \
         /userdata/system/logs/retropie-web-install.log \
         /userdata/system/logs/retropie-web.log /userdata/system/logs/retropie-web.log.1
  if [ "$PURGE" = 1 ]; then
    rm -rf "$BASE" "$TYPES_DIR"
    note "accounts, appearance and settings removed too"
  else
    note "kept: accounts, appearance, layout, backups and settings ($STATE, $TYPES_DIR); --purge removes them"
  fi
  exit 0
}
[ "$UNINSTALL" = 1 ] && uninstall

case "$BATOCERA" in
  [0-9]*) ;;
  *) die "Unknown Batocera version: $(cat /usr/share/batocera/batocera.version)" ;;
esac
BATOCERA_N=${BATOCERA%%[!0-9]*}
[ "$BATOCERA_N" -ge 44 ] || die "This is Batocera $BATOCERA; the panel needs Batocera 44 or later (older ones draw the screen differently)."
case "$(uname -m)" in
  x86_64)  ARCH=amd64 ;;
  aarch64) ARCH=arm64 ;;
  *)       die "Unsupported processor: $(uname -m) (the panel runs on 64-bit PCs and Raspberry Pis)." ;;
esac
case "$BOARD" in
  x86_64*|x86-64*) PI=0 ;;
  bcm2711|bcm2712|bcm2837) PI=1 ;;
  *) die "Unsupported board: $BOARD (the panel supports Batocera for PCs and for the Raspberry Pi 3, 4 and 5)." ;;
esac
echo "Arcade web panel: installing for Batocera $BATOCERA ($BOARD, $ARCH)"
[ "$BATOCERA_N" -gt 44 ] && warn "This panel was made for Batocera 44; installing on Batocera $BATOCERA anyway."
python3 -c 'import aiohttp, evdev, PIL' 2>/dev/null \
  || die "Batocera's Python lacks a module the panel needs (aiohttp, evdev or PIL)."

mkdir -p "$BASE" "$STATE" "$BASE/bin"
chmod 700 "$STATE" 2>/dev/null || true
exec 9>>"$STATE/install.lock"
flock -n 9 || die "Another install or update of the web panel is running."
ADMIN_CREATED=0

# shellcheck disable=SC1090
. "$TOP/batocera/versions"
CADDY_VERSION=$(sed -n 's/^CADDY_VERSION=\([^ ]*\).*/\1/p' "$TOP/install.sh")
MEDIAMTX_VERSION=$(sed -n 's/^MEDIAMTX_VERSION=\([^ ]*\).*/\1/p' "$TOP/install.sh")
[ -n "$CADDY_VERSION" ] && [ -n "$MEDIAMTX_VERSION" ] || die "install.sh does not say which Caddy and MediaMTX to use."
BCRYPT_URL=$(eval echo "\${BCRYPT_URL_$ARCH}")
BCRYPT_SHA256=$(eval echo "\${BCRYPT_SHA256_$ARCH}")

# ---------------------------------------------------------------------------------------------- downloads
fetch() { curl -fsSL --retry 2 --connect-timeout 20 -o "$2" "$1"; }
put() {          # put SOURCE DESTINATION MODE: written next to its place, then renamed over it
  mkdir -p "$(dirname "$2")"
  cp -f "$1" "$2.arcade-new" && { chmod "$3" "$2.arcade-new" 2>/dev/null || true; } && mv -f "$2.arcade-new" "$2"
}
DL=$BASE/.download
rm -rf "$DL"; mkdir -p "$DL"
trap 'rm -rf "$DL"' EXIT

step 5 "Downloads"
if [ "$(cat "$BASE/lib/.wheel" 2>/dev/null)" = "$BCRYPT_URL" ] && PYTHONPATH=$BASE/lib python3 -c 'import bcrypt' 2>/dev/null; then
  note "bcrypt $BCRYPT_VERSION is there"
else
  note "bcrypt $BCRYPT_VERSION (Python's password hashing; Batocera does not have it)"
  progress 8 "Downloads: bcrypt"
  fetch "$BCRYPT_URL" "$DL/bcrypt.whl" || die "Downloading bcrypt failed (is the arcade online?)."
  echo "$BCRYPT_SHA256  $DL/bcrypt.whl" | sha256sum -c --quiet - || die "The bcrypt download does not match its checksum."
  rm -rf "$BASE/lib.new" && mkdir -p "$BASE/lib.new"
  python3 -I -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$DL/bcrypt.whl" "$BASE/lib.new"
  PYTHONPATH=$BASE/lib.new python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import bcrypt; bcrypt.checkpw(b"x", bcrypt.hashpw(b"x", bcrypt.gensalt(4)))' "$BASE/lib.new" \
    || die "bcrypt does not work on this machine."
  echo "$BCRYPT_URL" > "$BASE/lib.new/.wheel"
  rm -rf "$BASE/lib.old"; [ -d "$BASE/lib" ] && mv "$BASE/lib" "$BASE/lib.old"
  mv "$BASE/lib.new" "$BASE/lib" && rm -rf "$BASE/lib.old"
fi

if [ -x "$BASE/bin/caddy" ] && "$BASE/bin/caddy" version 2>/dev/null | grep -q "^v$CADDY_VERSION\b"; then
  note "Caddy $CADDY_VERSION is there"
else
  note "Caddy $CADDY_VERSION (the web server in front of the panel)"
  progress 15 "Downloads: Caddy"
  f="caddy_${CADDY_VERSION}_linux_${ARCH}.tar.gz"
  url="https://github.com/caddyserver/caddy/releases/download/v$CADDY_VERSION"
  fetch "$url/$f" "$DL/$f" && fetch "$url/caddy_${CADDY_VERSION}_checksums.txt" "$DL/sums" || die "Downloading Caddy failed."
  (cd "$DL" && grep -E "[[:space:]][*]?$f\$" sums | sha512sum -c --quiet -) || die "The Caddy download does not match its checksum."
  tar -xzf "$DL/$f" -C "$DL" caddy && put "$DL/caddy" "$BASE/bin/caddy" 755 || die "Could not unpack Caddy."
fi

if [ -x "$BASE/bin/mediamtx" ] && [ "$("$BASE/bin/mediamtx" --version 2>/dev/null)" = "$MEDIAMTX_VERSION" ]; then
  note "MediaMTX $MEDIAMTX_VERSION is there"
else
  note "MediaMTX $MEDIAMTX_VERSION (the stream server)"
  progress 30 "Downloads: MediaMTX"
  f="mediamtx_${MEDIAMTX_VERSION}_linux_${ARCH}.tar.gz"
  url="https://github.com/bluenviron/mediamtx/releases/download/$MEDIAMTX_VERSION"
  fetch "$url/$f" "$DL/$f" && fetch "$url/checksums.sha256" "$DL/sums" || die "Downloading MediaMTX failed."
  (cd "$DL" && grep -E "[[:space:]][*]?$f\$" sums | sha256sum -c --quiet -) || die "The MediaMTX download does not match its checksum."
  tar -xzf "$DL/$f" -C "$DL" mediamtx && put "$DL/mediamtx" "$BASE/bin/mediamtx" 755 || die "Could not unpack MediaMTX."
fi
[ -x "$BASE/bin/caddy" ] && [ -x "$BASE/bin/mediamtx" ] \
  || die "Programs cannot run from $BASE (is /userdata on a disk that does not allow it?)."

# ---------------------------------------------------------------------------------------------- update safety
# An update first saves the panel as it is (a snapshot), then replaces it. If the install fails after that, or the
# panel does not answer once restarted, the snapshot is put back. If it is cut off (power, a restart), the
# service puts it back at the next start (retropie-web start, while state/rollback/PENDING is there).
take_snapshot() {
  local old f
  old=$(head -1 "$BASE/app/VERSION" 2>/dev/null || true)
  case "$old" in ''|'$Format'*) old="" ;; esac
  rm -rf "$SNAP.new" && mkdir -p "$SNAP.new" && chmod 700 "$SNAP.new"
  # the panel's folder without Caddy, MediaMTX and bcrypt (every version can use the newest of those)
  tar -cpf "$SNAP.new/files.tar" -C "$BASE" --exclude=bin/caddy --exclude=bin/mediamtx \
      --exclude=__pycache__ --exclude='*.arcade-new' app etc bin || return 1
  : > "$SNAP.new/outside.txt"
  for f in "$SERVICE_FILE" "$ENTRY" "$ENTRY.keys"; do
    [ -e "$f" ] && printf '%s\n' "${f#/}" >> "$SNAP.new/outside.txt"
  done
  tar -cpf "$SNAP.new/outside.tar" -C / -T "$SNAP.new/outside.txt" || return 1
  [ -d "$STATE/installed" ] && cp -a "$STATE/installed" "$SNAP.new/installed"
  printf '%s\n' "$old" > "$SNAP.new/version"
  # how to put it back: written now, so it is this install's own, whatever state the update leaves behind
  cat > "$SNAP.new/restore.sh" <<'EOF'
#!/bin/bash
# Puts the web panel back as it was before an update (batocera/install.sh made this snapshot first).
#   restore.sh failed|manual   now, restarting the panel
#   restore.sh boot            at start-up, before the panel starts (retropie-web start runs it)
set -u
why=${1:-manual}
SNAP=$(cd "$(dirname "$0")" && pwd)
STATE=$(dirname "$SNAP")
BASE=$(dirname "$STATE")
step() {
  echo "    $2"
  [ -n "${ARCADE_PANEL_PROGRESS:-}" ] && { printf '%s\t%s\n' "$1" "$2" > "$ARCADE_PANEL_PROGRESS.part" && mv -f "$ARCADE_PANEL_PROGRESS.part" "$ARCADE_PANEL_PROGRESS"; } 2>/dev/null
  return 0
}
step 20 "Putting back the previous version's files"
tmp=$BASE/.restore
rm -rf "$tmp" && mkdir -p "$tmp" && tar -xpf "$SNAP/files.tar" -C "$tmp" \
  || { echo "xx  Putting back the files failed." >&2; exit 1; }
# app/ and etc/ as whole folders (renamed, so a cut-off leaves one or the other), bin/ file by file
for d in app etc; do
  [ -d "$tmp/$d" ] || continue
  rm -rf "$BASE/$d.old"
  [ -d "$BASE/$d" ] && mv "$BASE/$d" "$BASE/$d.old"
  mv "$tmp/$d" "$BASE/$d" && rm -rf "$BASE/$d.old"
done
mkdir -p "$BASE/bin"
for f in "$BASE"/bin/*; do                   # what the update added (Caddy and MediaMTX stay)
  n=${f##*/}
  case "$n" in caddy|mediamtx) continue ;; esac
  [ -e "$tmp/bin/$n" ] || [ -L "$tmp/bin/$n" ] || rm -f "$f"
done
for f in "$tmp"/bin/*; do
  { [ -e "$f" ] || [ -L "$f" ]; } && mv -f "$f" "$BASE/bin/"
done
[ -s "$SNAP/outside.tar" ] && tar -xpf "$SNAP/outside.tar" -C /    # the service script and the Ports entry
rm -rf "$tmp" "$STATE/installed" "$BASE/app.new" "$BASE/etc.new" "$BASE/lib.new" "$BASE/.download"
[ -d "$SNAP/installed" ] && cp -a "$SNAP/installed" "$STATE/installed"
if [ "$why" != boot ]; then                  # at start-up the panel has not started yet
  step 70 "Restarting the panel"
  bash "$BASE/bin/retropie-web" restart 9>&-
fi
# the speakers' mute noted for the next start: the version that is back may not keep it up to date, and an old note
# must not mute the arcade at a later start. Removed after the restart, once the supervisor of the version that
# went away cannot write it again; a version that keeps the note writes it again within seconds.
rm -f "$STATE/speakers"
printf '%s\t%s\n' "$why" "$(cat "$SNAP/version")" > "$STATE/update.rollback"
step 100 "The previous version is back"
rm -rf "$SNAP"
# an update that failed or was cut off: the snapshot from before it (if any) is the previous version again
[ "$why" != manual ] && [ -d "$SNAP.kept" ] && mv "$SNAP.kept" "$SNAP"
exit 0
EOF
  # the snapshot of an earlier update stays aside until this one is done: if this one is undone, it is back
  if [ -d "$SNAP" ] && [ ! -e "$SNAP/PENDING" ]; then rm -rf "$SNAP.kept" && mv "$SNAP" "$SNAP.kept"; else rm -rf "$SNAP"; fi
  mv "$SNAP.new" "$SNAP" && touch "$SNAP/PENDING" && sync
}

panel_answers() {   # the panel answers through Caddy (its pages, and control.py behind them) within $1 seconds
  local i
  for i in $(seq 1 "$1"); do
    [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1/auth/appearance.js 2>/dev/null)" = 200 ] && return 0
    sleep 1
  done
  return 1
}

undo_on_failure() {   # the EXIT trap from the snapshot on: a failed install puts the previous version back
  local rc=$?
  trap - EXIT
  rm -rf "$DL"
  if [ "$rc" != 0 ] && [ -e "$SNAP/PENDING" ]; then
    say "Putting back the previous version"
    if bash "$SNAP/restore.sh" failed; then
      note "the update did not work out: the previous version ($(cut -f2 "$STATE/update.rollback" | grep . || echo "a development version")) is back"
    else
      warn "Putting back the previous version failed. Run the installer again from a PC."
    fi
  fi
  exit "$rc"
}

# ---------------------------------------------------------------------------------------------- files
map_entries() {   # every file to install, as "SOURCE<tab>DESTINATION<tab>MODE<tab>WHAT", from files.map
  local src dst mode what f
  local -A skip=()
  while IFS=$'\t' read -r src dst mode what; do
    case "$src" in ''|'#'*) continue ;; esac
    if [ "$dst" = - ]; then skip[$src]=1; continue; fi
    if [ "${src%/}" != "$src" ]; then                 # a folder: every file below it
      [ -d "$TOP/$src" ] || continue
      while IFS= read -r -d '' f; do
        f=${f#"$TOP/"}
        [ -n "${skip[$f]:-}" ] && continue
        printf '%s\t%s\t%s\t%s\n' "$f" "$dst${f#"$src"}" "$mode" "${what:-}"
      done < <(find "$TOP/$src" -type f ! -path '*/__pycache__/*' ! -name '*.pyc' ! -name '*.arcade-new' -print0 | sort -z)
    else
      [ -f "$TOP/$src" ] || die "The release is incomplete: $src is missing."
      [ "${dst%/}" != "$dst" ] && dst=$dst${src##*/}
      printf '%s\t%s\t%s\t%s\n' "$src" "$dst" "$mode" "${what:-}"
    fi
  done < "$TOP/batocera/files.map"
}

step 60 "Panel files"
if [ -e "$BASE/app/control.py" ]; then   # an update: keep the panel as it is, to put it back if need be
  take_snapshot || die "Could not save the current version before updating (is the disk full?)."
  trap undo_on_failure EXIT
  trap 'exit 143' TERM INT HUP
  note "saved the current version (to put back if the update fails)"
fi
rm -rf "$BASE/app.new" "$BASE/etc.new"
mkdir -p "$BASE/app.new" "$BASE/etc.new"
declare -A IN_BIN=()
n=0
while IFS=$'\t' read -r src dst mode what; do
  [ "$what" = menu ] && [ "$MENU" = 0 ] && continue
  case "$dst" in
    /*)    target=$dst ;;
    app/*) target=$BASE/app.new/${dst#app/} ;;
    etc/*) target=$BASE/etc.new/${dst#etc/} ;;
    bin/*) target=$BASE/$dst; IN_BIN[${dst#bin/}]=1 ;;
    *)     die "files.map: unknown destination $dst" ;;
  esac
  if [ "$mode" = auto ]; then
    if [ "$(head -c 2 "$TOP/$src")" = '#!' ]; then mode=755; else mode=644; fi
  fi
  file=$TOP/$src
  case "$what" in
    www)  sed "s#/opt/arcade-panel/www#$BASE/app/www#g" "$file" > "$DL/generated"; file=$DL/generated ;;
    hook) sed "s#^\([[:space:]]*runOnDemand:\).*#\1 $BASE/bin/arcade-capture-run.sh#" "$file" > "$DL/generated"; file=$DL/generated ;;
  esac
  put "$file" "$target" "$mode" || die "Could not write $target."
  n=$((n + 1))
done < <(map_entries)
# ffmpeg under another name for the stream (Batocera's recorder stops recordings with pkill -f "ffmpeg.*x11grab")
if ln -sfn /usr/bin/ffmpeg "$BASE/bin/arcade-grab.arcade-new" 2>/dev/null; then
  mv -Tf "$BASE/bin/arcade-grab.arcade-new" "$BASE/bin/arcade-grab"
else                                               # a disk without links (exFAT): a small script instead
  printf '#!/bin/bash\nexec -a "$0" /usr/bin/ffmpeg "$@"\n' > "$DL/arcade-grab" && put "$DL/arcade-grab" "$BASE/bin/arcade-grab" 755
fi
IN_BIN[arcade-grab]=1; IN_BIN[caddy]=1; IN_BIN[mediamtx]=1
for f in "$BASE"/bin/*; do                         # scripts of an older version that this one no longer has
  [ -n "${IN_BIN[${f##*/}]:-}" ] || rm -f "$f"
done
"$BASE/bin/caddy" validate --config "$BASE/etc.new/Caddyfile" --adapter caddyfile >"$DL/caddy-check" 2>&1 \
  || { tail -5 "$DL/caddy-check"; die "The web server's configuration did not validate."; }
for d in etc app; do                               # whole folders, each in one step
  rm -rf "$BASE/$d.old"
  [ -d "$BASE/$d" ] && mv "$BASE/$d" "$BASE/$d.old"
  mv "$BASE/$d.new" "$BASE/$d" && rm -rf "$BASE/$d.old"
done
note "$n files installed ($BASE, the service script$([ "$MENU" = 1 ] && echo ' and the Ports entry'))"
# shellcheck disable=SC1091
. "$BASE/etc/env.sh"

# ---------------------------------------------------------------------------------------------- Batocera
step 68 "Batocera settings"
# set_key KEY VALUE [only-if-unset]: in batocera.conf, remembering the value it had before (for --uninstall)
set_key() {
  local old rc=0
  old=$(batocera-settings-get "$1" 2>/dev/null) || rc=$?
  [ "$rc" = 0 ] && [ -n "$3" ] && return 0
  [ "$rc" = 0 ] && [ "$old" = "$2" ] && return 0
  if ! grep -q "^$1	" "$CONF_BEFORE" 2>/dev/null; then
    if [ "$rc" = 0 ]; then printf '%s\tset\t%s\n' "$1" "$old"; else printf '%s\tunset\n' "$1"; fi >> "$CONF_BEFORE"
  fi
  batocera-settings-set "$1" "$2"
  CHANGED="$CHANGED $1"
}
if game_running && ! menu_running; then
  warn "A game is running: its settings are left as they are. Quit the game and run this again for them."
else
  CHANGED=""
  # in-game buttons and players 1 / 2 from the browser: RetroArch's network commands and network pads (the
  # firewall keeps these ports to the machine itself). The pads of players 3 to 8 are for the web pad's extra
  # player: it drives the first player with no controller (app/game_pad.py). Batocera writes RetroArch's settings at
  # every game start from batocera.conf.
  for k in $NET_KEYS; do set_key "$k" true ""; done
  set_key global.retroarch.network_cmd_port 55355 ""
  set_key global.retroarch.network_remote_base_port 55400 ""
  # PlayStation games: a DualShock (analog sticks, L3 / R3) for players 1 and 2, unless a type is chosen already
  set_key psx.controller1_pcsx 517 keep
  set_key psx.controller2_pcsx 517 keep
  if [ -n "$CHANGED" ]; then
    parts=""
    case "$CHANGED" in *network*) parts="RetroArch's network control on, for the web pad and the game menu" ;; esac
    case "$CHANGED" in *pcsx*) parts="${parts:+$parts, and }a DualShock for PlayStation games" ;; esac
    note "Batocera's settings: ${parts:-updated}"
  else
    note "Batocera's settings: already set for the panel"
  fi
  over=$(grep -E '^[A-Za-z0-9_+-]+\.retroarch\.network_(cmd|remote)_' /userdata/system/batocera.conf | grep -v '^global\.' || true)
  [ -n "$over" ] && warn "batocera.conf has system-specific network settings that win over the panel's: $(echo $over)"
fi

# ---------------------------------------------------------------------------------------------- accounts
step 78 "Accounts"
COUNT=$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import accounts; print(len(accounts.read()))' "$BASE/app")
if [ "$COUNT" = 0 ]; then
  python3 "$BASE/app/arcade-panel-passwd" --default-admin | sed 's/^/    /'
  ADMIN_CREATED=1
else
  note "keeping the existing accounts: $(python3 "$BASE/app/arcade-panel-passwd" --list | awk '{print $1}' | paste -sd' ')"
fi
chmod 600 "$ARCADE_LOGIN_FILE" 2>/dev/null || true

# ---------------------------------------------------------------------------------------------- leftovers
# the progress screen of an install from the boot drive and its hidden entry in Pygame, if the arcade was switched
# off before that install took them away (bin/sd-card.sh clean: not while an install from the drive is due or runs)
{ bash "$TOP/batocera/bin/sd-card.sh" clean 2>&1 || true; } | sed 's/^/    /'

# ---------------------------------------------------------------------------------------------- Ports entry
if [ "$MENU" = 1 ]; then
  step 82 "Ports entry"
  # its name, text and picture in Ports' game list (EmulationStation's API cannot set them for Ports, which is a
  # group of systems); EmulationStation then reads its lists again. The picture has empty space around the icon:
  # Batocera's themes fill a tile with it and cut off what sticks out
  python3 -I - "$PORTS/gamelist.xml" "$BASE/app/menu/webpanel-ports.png" <<'EOF'
import os, sys, xml.etree.ElementTree as ET
path, image = sys.argv[1], sys.argv[2]
tree = ET.parse(path) if os.path.exists(path) else ET.ElementTree(ET.Element("gameList"))
root = tree.getroot()
game = next((g for g in root.findall("game") if g.findtext("path") in ("./Web Panel.sh", "/userdata/roms/ports/Web Panel.sh")), None)
if game is None:
    game = ET.SubElement(root, "game")
for tag, text in (("path", "./Web Panel.sh"), ("name", "Web Panel"),
                  ("desc", "Play and watch the arcade from a browser: the panel's address (with a QR code), its users "
                           "and passwords, updates (and putting back the previous version), and restarts of the panel "
                           "or its video stream."),
                  ("image", image), ("thumbnail", image)):
    el = game.find(tag)
    if el is None:
        el = ET.SubElement(game, tag)
    el.text = text
ET.indent(tree, "\t")
tree.write(path, encoding="utf-8", xml_declaration=True)
EOF
  if [ "$(es_code /caps)" != 200 ]; then
    note "\"Web Panel\" is in Ports (it shows once EmulationStation runs)"
  elif menu_running; then
    note "\"Web Panel\" is in Ports"            # (it is: its menu runs this; ES would hold a reload until it ends)
  elif game_running; then
    note "\"Web Panel\" is in Ports (it shows once EmulationStation reads its game lists again, after the game)"
  else
    es_code /reloadgames 60 >/dev/null
    note "\"Web Panel\" is in Ports"
  fi
fi

boot_hook_install

# >>> game hook (settings per controller type, button combinations) >>>
# Batocera's launcher runs every program in /userdata/system/scripts before and after each game; the panel's applies
# the cabinet page's settings per controller type to that game and asks the panel to set up the button combinations
# saved for that platform (it does nothing when there are none).
put "$TOP/batocera/scripts/retropie_web" "$GAME_HOOK" 755 || warn "Could not write $GAME_HOOK: the cabinet page's All platforms and Hotkeys in games settings and button combinations will not work in games."
# <<< game hook <<<

# ---------------------------------------------------------------------------------------------- service
step 86 "Service: restarting the panel"
batocera-services enable retropie_web
bash "$BASE/bin/retropie-web" stop 9>&- >/dev/null || true
bash "$BASE/bin/retropie-web" start 9>&- | sed 's/^/    /'
progress 93 "Service: checking that the panel answers"
panel_answers 90 || { bash "$BASE/bin/retropie-web" status 9>&- | sed 's/^/    /'; grep -E " (control|stream|retropie-web): " /userdata/system/logs/retropie-web.log | tail -15 | sed 's/^/    /';
                      die "The web panel did not answer after its restart."; }
bash "$BASE/bin/retropie-web" status 9>&- | sed -n '2,4p' | sed 's/^ */    /'

# ---------------------------------------------------------------------------------------------- done
rm -f "$SNAP/PENDING"; rm -rf "$SNAP.kept"; trap - EXIT TERM INT HUP   # from here on the update counts as done
rm -rf "$DL"
if [ "$TOP" != "$STATE/installed" ]; then  # this release, for "Repair" (Admin Panel > System)
  rm -rf "$STATE/installed.new" && mkdir -p "$STATE/installed.new" \
    && tar -C "$TOP" --exclude=./.git --exclude=./local --exclude=./android --exclude=./backup --exclude=./secrets \
           --exclude=__pycache__ -cf - . | tar -C "$STATE/installed.new" -xf - \
    && rm -rf "$STATE/installed" && mv "$STATE/installed.new" "$STATE/installed" \
    || warn "Could not keep a copy of this release for Repair."
fi
step 100 "Done"
IP=$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1)
note "Open the panel in a browser:  http://${IP:-$(hostname).local}/"
[ "$ADMIN_CREATED" = 1 ] && note 'Sign in as "admin" with the password "admin"; you will be asked to choose your own.'
[ "$MENU" = 1 ] && note "In EmulationStation: Ports > Web Panel shows the address with a QR code, and more."
if [ "$(batocera-settings-get system.security.enabled 2>/dev/null || true)" != 1 ]; then
  warn "Batocera shares its whole disk on the network, to anyone, by default. The panel hides its own files"
  warn "there (accounts, keys, code), but the rest stays open. To close it: in EmulationStation, System Settings >"
  warn "Security > Enforce security (Batocera then asks for a password on the network share and for SSH)."
fi
exit 0
