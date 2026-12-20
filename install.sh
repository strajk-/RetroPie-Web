#!/bin/bash
# Install or update the arcade web panel on a RetroPie or Batocera (44 or later) arcade.
#
# From a Linux or macOS PC, in the unpacked project folder:   ./install.sh   (or: bash install.sh)
#   It asks which system the arcade runs (1 RetroPie, 2 Batocera), finds the arcade in your network, asks for its
#   password once, sends the panel there and installs it. From Windows, double-click install.cmd: it does the same.
#   RetroPie: the password is raspberry unless it was changed, and SSH must be on in the arcade, once: RetroPie
#   menu > RASPI-CONFIG > Interface Options > SSH.
#   Batocera: it signs in as root, whose password is linux unless Batocera's security is on; SSH is on unless it
#   was turned off in Batocera's settings. batocera/install.sh does the work there.
# Or without SSH: put the arcade's SD card (Batocera: its boot drive, an SD card or USB stick) in the PC first.
#   It offers to put the panel on the card, and the arcade installs it by itself when it next starts (it needs the
#   internet then). See tools/sd-card.sh and batocera/bin/sd-card.sh. Say no, and it asks which system the arcade
#   runs and goes on over the network.
# On the arcade itself it installs right there, for the system it runs: sudo ./install.sh (Batocera: ./install.sh).
#
# Running it again updates the panel; its accounts, appearance, cabinet layout and settings stay.
#
#   --yes          take the default answer to every question (from a PC: RetroPie, unless --batocera is given)
#   --with-sound   add PulseAudio for sound in the stream if there is no sound server (asked otherwise);
#   --no-sound     ... or do not, without asking
#   --no-menu      do not add "Web Panel" to the RetroPie menu
#   --uninstall    on the arcade itself: stop and remove the panel (accounts and settings stay; add --purge to
#                  remove those too)
#   from a PC:     --retropie or --batocera: the system the arcade runs, instead of the question,
#                  --arcade ADDRESS (default retropie.local; Batocera: batocera.local),
#                  --user NAME (default pi; Batocera: root), --port N, --key FILE,
#                  --no-browser (do not open the panel at the end),
#                  --sd-card FOLDER (the card's boot partition as this PC shows it; found by itself otherwise;
#                  on Batocera's boot drive, its partition BATOCERA)
#   --here         install on this machine, never send it elsewhere
set -euo pipefail

MEDIAMTX_VERSION=v1.22.1        # the versions this panel was tested with
CADDY_VERSION=2.11.9            # (only downloaded where the system has no caddy package)
# added to the SD card's cmdline.txt: runs arcade-panel/sd-card.sh once at the next start (its boot partition is
# /boot/firmware or /boot); if that folder is gone, removes itself again. tools/install.ps1 has the same text.
CARD_TRIGGER="systemd.run=\"/bin/sh -c 'cd /boot/firmware/arcade-panel 2>/dev/null||cd /boot/arcade-panel&&exec /bin/bash sd-card.sh boot;sed -i s/.systemd.run=.*// /boot/firmware/cmdline.txt /boot/cmdline.txt;true'\" systemd.run_success_action=reboot systemd.unit=kernel-command-line.target"
# Batocera's boot drive: postshare.sh on it, which Batocera runs at every start once /userdata is mounted, runs
# retropie-web/batocera/bin/sd-card.sh (which then takes it out again); a postshare.sh of the user's own is kept as
# retropie-web/postshare.sh.before and still runs. tools/install.ps1 has the same text.
BATOCERA_HOOK='#!/bin/bash
# RetroPie-Web: installs the web panel that a PC put on this drive (retropie-web/), then takes itself out again.
[ "$1" = start ] && [ -f /boot/retropie-web/batocera/bin/sd-card.sh ] && bash /boot/retropie-web/batocera/bin/sd-card.sh boot
[ -f /boot/retropie-web/postshare.sh.before ] && bash /boot/retropie-web/postshare.sh.before "$@"
true'

ARGS=("$@")
YES=0; MENU=1; UNINSTALL=0; PURGE=0; WITH_SOUND=0; HERE_ONLY=0; NO_BROWSER=0; BATOCERA=0
PLATFORM=""      # retropie or batocera: from --retropie / --batocera, a boot drive in the PC, or the question
ARCADE=""; SSH_USER=pi; SSH_PORT=22; SSH_KEY=""; SD_CARD=""; USER_GIVEN=0
while [ $# -gt 0 ]; do
  case "$1" in
    --yes|-y)     YES=1 ;;
    --no-menu)    MENU=0 ;;
    --with-sound) WITH_SOUND=1 ;;
    --no-sound)   WITH_SOUND=-1 ;;
    --uninstall)  UNINSTALL=1 ;;
    --purge)      PURGE=1 ;;
    --here)       HERE_ONLY=1 ;;
    --no-browser) NO_BROWSER=1 ;;
    --retropie|--batocera)
      [ -z "$PLATFORM" ] || [ "$PLATFORM" = "${1#--}" ] || { echo "--retropie and --batocera do not go together" >&2; exit 2; }
      PLATFORM=${1#--} ;;
    --arcade|--user|--port|--key|--sd-card)
      [ $# -ge 2 ] || { echo "$1 needs a value (see --help)" >&2; exit 2; }
      case "$1" in
        --arcade) ARCADE=$2 ;; --user) SSH_USER=$2; USER_GIVEN=1 ;; --port) SSH_PORT=$2 ;; --key) SSH_KEY=$2 ;; --sd-card) SD_CARD=$2 ;;
      esac
      shift ;;
    --help|-h)    sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
    *)            echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done

HERE=$(cd "$(dirname "$0")" && pwd)
PI="$HERE/pi"
STATE=/var/lib/arcade-panel
CONFIGS=/opt/retropie/configs
GAMELIST=$CONFIGS/all/emulationstation/gamelists/retropie/gamelist.xml
export DEBIAN_FRONTEND=noninteractive
APT_OPTS=(-y -q -o Dpkg::Options::=--force-confold)

# colours only on a terminal (the PC installers show the arcade's output in their own window)
if [ -t 1 ]; then B=$'\033[1m' Y=$'\033[33m' R=$'\033[31m' N=$'\033[0m'; else B="" Y="" R="" N=""; fi
say()  { printf '\n%s==> %s%s\n' "$B" "$*" "$N"; }
note() { printf '    %s\n' "$*"; }
# Progress for the System page and the RetroPie menu: with ARCADE_PANEL_PROGRESS set to a file, each step writes
# "PERCENT<tab>WHAT" there (update.py reads it). Without it nothing is written.
progress() {
  [ -n "${ARCADE_PANEL_PROGRESS:-}" ] || return 0
  { printf '%s\t%s\n' "$1" "$2" > "$ARCADE_PANEL_PROGRESS.part" && mv -f "$ARCADE_PANEL_PROGRESS.part" "$ARCADE_PANEL_PROGRESS"; } 2>/dev/null || true
}
step() { say "$2"; progress "$1" "$2"; }       # step PERCENT NAME: a new part of the install
# apt-get's own progress (-o APT::Status-Fd=3) as ours, from $1 to $2 percent: downloads fill the first half,
# unpacking and setting up the second. Reads to the end whatever happens, so apt never loses its status pipe.
apt_progress() {
  local from=$1 to=$2 what=$3 fetching=${4:-$3: downloading} kind item pct desc p
  while IFS=: read -r kind item pct desc; do
    p=${pct%%.*}
    [[ "$p" =~ ^[0-9]+$ ]] && [ "$p" -le 100 ] || continue
    case "$kind" in
      dlstatus) progress $(( from + (to - from) * p / 200 )) "$fetching (${desc#Retrieving })" ;;
      pmstatus) desc=${desc%% (*}; progress $(( from + (to - from) / 2 + (to - from) * p / 200 )) "$what: ${desc,}" ;;
    esac
  done
  cat >/dev/null 2>&1 || true
}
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

# ---------------------------------------------------------------------------------------------- from a PC
set_platform() { # set_platform retropie|batocera: the system the arcade runs, with its defaults
  PLATFORM=$1
  if [ "$1" = batocera ]; then
    BATOCERA=1
    [ "$USER_GIVEN" = 1 ] || SSH_USER=root           # Batocera has no other user (and no sudo)
  else
    BATOCERA=0
    [ "$USER_GIVEN" = 1 ] || SSH_USER=pi
  fi
}

# the question, when no option and no boot drive in this computer has said which system the arcade runs
# (Enter alone: RetroPie, what the installer did before it asked)
ask_platform() {
  local answer
  note "Which system does your arcade run?"
  note "  1  RetroPie"
  note "  2  Batocera"
  while :; do
    read -r -p "    Type 1 or 2 (Enter: 1, RetroPie): " answer </dev/tty || answer=""
    answer=$(printf '%s' "$answer" | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')
    case "$answer" in
      ''|1|retropie) set_platform retropie; break ;;
      2|batocera)    set_platform batocera; break ;;
      *)             note "Please type 1 for RetroPie or 2 for Batocera." ;;
    esac
  done
  echo
}

reachable() {    # host port: does it answer within 5 seconds?
  ( exec 3<>"/dev/tcp/$1/$2" ) 2>/dev/null &
  local pid=$! rc=0
  ( sleep 5; kill "$pid" 2>/dev/null ) &
  local timer=$!
  wait "$pid" 2>/dev/null || rc=$?
  kill "$timer" 2>/dev/null; wait "$timer" 2>/dev/null || true
  return $rc
}

# the arcade's IPv4 address: the panel is opened by number, as browsers that get an IPv6 address for a .local
# name cannot use its low-latency stream (WebRTC). The name itself when it does not resolve.
ipv4_of() {
  local ip=""
  case "$1" in *[!0-9.]*) ;; *) echo "$1"; return ;; esac
  if command -v getent >/dev/null 2>&1; then
    ip=$(getent ahostsv4 "$1" 2>/dev/null | awk 'NR == 1 {print $1}')
  elif command -v dscacheutil >/dev/null 2>&1; then                    # macOS
    ip=$(dscacheutil -q host -a name "$1" 2>/dev/null | awk '/^ip_address:/ {print $2; exit}')
  fi
  echo "${ip:-$1}"
}

ask_sound() {
  if [ "$WITH_SOUND" = 0 ]; then
    note "Sound in the stream needs a sound server on the arcade. RetroPie leaves one out on purpose, as it"
    note "costs some performance; without it the stream has no sound."
    if ask "Add one (PulseAudio) if the arcade has none?" n; then WITH_SOUND=1; else WITH_SOUND=-1; fi
  fi
  INSTALL_FLAGS=""
  [ "$WITH_SOUND" = 1 ] && INSTALL_FLAGS="--with-sound"
  [ "$WITH_SOUND" = -1 ] && INSTALL_FLAGS="--no-sound"
  [ "$MENU" = 0 ] && INSTALL_FLAGS="$INSTALL_FLAGS --no-menu"
  return 0
}

find_card() {    # a Raspberry Pi SD card's boot partition, as this PC shows it
  local d
  for d in /media/*/* /media/* /run/media/*/* /mnt/* /Volumes/*; do
    [ -f "$d/batocera-boot.conf" ] && continue        # Batocera's boot drive: find_batocera_card
    [ -f "$d/cmdline.txt" ] && [ -f "$d/config.txt" ] && ls "$d" 2>/dev/null | grep -q '\.dtb$' \
      && { echo "$d"; return 0; }
  done
  return 1
}

find_batocera_card() {   # Batocera's boot drive (its partition BATOCERA: an SD card, a USB stick), as this PC shows it
  local d
  for d in /media/*/* /media/* /run/media/*/* /mnt/* /Volumes/*; do
    [ -f "$d/batocera-boot.conf" ] && [ -d "$d/boot" ] && { echo "$d"; return 0; }
  done
  return 1
}

# put the panel on Batocera's boot drive; the arcade installs it at its next start (batocera/bin/sd-card.sh)
to_batocera_card() {
  local card=${1%/} dst keep=""
  dst=$card/retropie-web
  [ -f "$card/batocera-boot.conf" ] || die "$card is not Batocera's boot drive (it has no batocera-boot.conf)."
  [ -f "$HERE/batocera/bin/sd-card.sh" ] || die "batocera/ is missing next to this script."
  note "The arcade's boot drive (Batocera): $card"
  say "Putting the web panel on the drive"
  # a postshare.sh of the user's own, kept by an earlier run, stays kept
  if [ -f "$dst/postshare.sh.before" ]; then keep=$(mktemp) && cp "$dst/postshare.sh.before" "$keep"; fi
  { rm -rf "$dst" && mkdir -p "$dst"; } 2>/dev/null \
    || die "Cannot write to the drive at $card (if its side has a lock switch, slide it up, away from LOCK)."
  { cp "$HERE/install.sh" "$dst/" && cp -R "$PI" "$dst/pi" && cp -R "$HERE/batocera" "$dst/batocera"; } \
    || die "Copying to the drive failed (is it full?)."
  rm -rf "$dst/batocera/tools"                       # (test tools; not in a release)
  find "$dst" \( -name __pycache__ -o -name '*.pyc' \) -prune -exec rm -rf {} +
  [ "$MENU" = 0 ] && printf '%s\n' "--no-menu" > "$dst/options"
  if [ -n "$keep" ]; then
    mv -f "$keep" "$dst/postshare.sh.before"
  elif [ -f "$card/postshare.sh" ] && ! grep -qF "# RetroPie-Web: installs the web panel" "$card/postshare.sh"; then
    cp "$card/postshare.sh" "$dst/postshare.sh.before" || die "Could not keep the drive's own postshare.sh."
  fi
  printf '%s\n' "$BATOCERA_HOOK" > "$card/postshare.sh" || die "Could not write postshare.sh on the drive."
  rm -f "$card/retropie-web-install.log"
  sync
  note "copied the panel to retropie-web/ and added postshare.sh, which Batocera runs at its next start"
  [ -f "$dst/postshare.sh.before" ] && note "(the drive's own postshare.sh is kept as retropie-web/postshare.sh.before and still runs)"
  printf '\n%sThe web panel is on the drive. Now:%s\n' "$B" "$N"
  note "1. Eject the drive (in your file manager: Eject, or Safely Remove) and put it back in the arcade."
  note "2. Switch the arcade on. It must be connected to the internet (a network cable, or Wi-Fi set up in"
  note "   EmulationStation's Network Settings)."
  note "3. Once it has started, it installs the panel by itself in a few minutes, with its progress on the screen,"
  note "   then shows the panel's address (a number like http://192.168.1.23/) with a QR code. Open that in a"
  note "   browser and sign in as admin with the password admin; you then choose your own. (Ports > Web Panel"
  note "   shows the address again.)"
  exit 0
}

to_card() {      # put the panel on the SD card; the arcade installs it at its next start (tools/sd-card.sh)
  local card=${1%/} dst line
  dst=$card/arcade-panel
  [ -f "$card/batocera-boot.conf" ] && to_batocera_card "$card"
  [ -f "$card/cmdline.txt" ] || die "$card is not a Raspberry Pi SD card (it has no cmdline.txt)."
  [ -f "$HERE/tools/sd-card.sh" ] || die "tools/sd-card.sh is missing next to this script."
  note "The arcade's SD card: $card"
  ask_sound
  say "Putting the web panel on the SD card"
  { rm -rf "$dst" && mkdir -p "$dst"; } 2>/dev/null \
    || die "Cannot write to the card at $card (if its side has a lock switch, slide it up, away from LOCK)."
  { cp "$HERE/install.sh" "$HERE/tools/sd-card.sh" "$dst/" && cp -R "$PI" "$dst/pi"; } \
    || die "Copying to the card failed (is it full?)."
  find "$dst" \( -name __pycache__ -o -name '*.pyc' \) -prune -exec rm -rf {} +
  printf '%s\n' "$INSTALL_FLAGS" > "$dst/options"
  printf '%s\n' "$CARD_TRIGGER" > "$dst/trigger"
  # cmdline.txt is one line: the start command is added at its end (and was perhaps from an earlier run)
  line=$(head -n 1 "$card/cmdline.txt" | tr -d '\r')
  line=${line//" $CARD_TRIGGER"/}
  printf '%s\n' "$line" > "$dst/cmdline.txt.before"
  printf '%s %s\n' "$line" "$CARD_TRIGGER" > "$card/cmdline.txt" || die "Could not change cmdline.txt on the card."
  sync
  note "copied the panel to arcade-panel/ and added a one-time start command to cmdline.txt"
  note "(the old one is kept as arcade-panel/cmdline.txt.before; the arcade undoes both when it starts)"
  printf '\n%sThe web panel is on the SD card. Now:%s\n' "$B" "$N"
  note "1. Eject the card (in your file manager: Eject, or Safely Remove) and put it back in the arcade."
  note "2. Switch the arcade on. It must be connected to the internet (RetroPie menu > WIFI, or a cable)."
  note "   It installs the panel by itself, showing its progress on the screen for a few minutes, then restarts."
  note "3. Open the address it shows at the end (a number like http://192.168.1.23/) in a browser, and sign in"
  note "   as admin with the password admin; you then choose your own. (The RetroPie menu's Web Panel entry"
  note "   shows the address too, with a QR code for phones.)"
  exit 0
}

from_pc() {
  local t host answer remote rc=0 url card from_drive=0 other=""
  [ -f "$PI/opt/arcade-panel/control.py" ] || die "Run this in the unpacked project folder (pi/ is missing next to it)."
  [ "$UNINSTALL" = 1 ] && die "To remove the panel, run the installer on the arcade itself with --uninstall (the README says how)."
  # with --yes, or with no terminal to ask on: RetroPie unless --batocera says otherwise, as before the question
  if [ -z "$PLATFORM" ] && { [ "$YES" = 1 ] || ! { : </dev/tty; } 2>/dev/null; }; then PLATFORM=retropie; fi
  # a boot drive in this computer says it too, without the question: a Raspberry Pi SD card is RetroPie's, a drive
  # with Batocera's partition is Batocera's. A drive found by itself says it only for that drive: if the panel
  # does not go on it, the arcade's system is asked (from_drive)
  if [ -z "$PLATFORM" ] && [ -n "$SD_CARD" ]; then
    if [ -f "$SD_CARD/batocera-boot.conf" ]; then PLATFORM=batocera; elif [ -f "$SD_CARD/cmdline.txt" ]; then PLATFORM=retropie; fi
  elif [ -z "$PLATFORM" ] && [ -z "$ARCADE" ]; then
    if find_card >/dev/null; then PLATFORM=retropie; elif find_batocera_card >/dev/null; then PLATFORM=batocera; fi
    [ -n "$PLATFORM" ] && from_drive=1
  fi
  [ -n "$PLATFORM" ] && set_platform "$PLATFORM"
  if [ -z "$PLATFORM" ] || [ "$from_drive" = 1 ]; then
    printf '%sInstall the arcade web panel%s\n\n' "$B" "$N"
  elif [ "$BATOCERA" = 1 ]; then
    printf '%sInstall the arcade web panel on your Batocera arcade%s\n\n' "$B" "$N"
  else
    printf '%sInstall the arcade web panel on your RetroPie arcade%s\n\n' "$B" "$N"
  fi
  [ -n "$SD_CARD" ] && to_card "$SD_CARD"
  if [ -z "$ARCADE" ] && [ "$BATOCERA" = 0 ] && card=$(find_card); then
    note "This computer has a Raspberry Pi SD card in it: $card"
    ask "Put the web panel on it? (Then the arcade installs it when it starts with the card.)" y && to_card "$card"
    [ "$from_drive" = 1 ] && PLATFORM=""
  fi
  # Batocera's boot drive (an SD card or USB stick). For RetroPie (--retropie, --yes or a RetroPie card in this
  # computer) only when asked for: the default answer leaves it alone
  if [ -z "$ARCADE" ] && card=$(find_batocera_card); then
    note "This computer has a Batocera boot drive in it: $card"
    if [ "$BATOCERA" = 1 ]; then
      ask "Put the web panel on it? (Then the arcade installs it when it starts from that drive.)" y && to_batocera_card "$card"
      [ "$from_drive" = 1 ] && PLATFORM=""
    else
      ask "Put the web panel for Batocera on it? (Then the arcade installs it when it starts from that drive.)" n \
        && to_batocera_card "$card"
    fi
  fi
  if [ -z "$PLATFORM" ]; then
    [ "$from_drive" = 1 ] && echo            # (a drive was offered just before)
    ask_platform
  fi
  for t in ssh tar; do
    command -v "$t" >/dev/null 2>&1 || die "This needs '$t'; install it with your system's package manager."
  done
  host=${ARCADE:-retropie.local}
  [ "$BATOCERA" = 1 ] && host=${ARCADE:-batocera.local}
  while [ "$BATOCERA" = 1 ] && ! reachable "$host" "$SSH_PORT"; do
    # no Batocera arcade by its usual name, but a RetroPie one: offer that (asked only: --yes stops here as before)
    if [ -z "$ARCADE" ] && [ "$host" = batocera.local ] && [ "$YES" = 0 ] && reachable retropie.local "$SSH_PORT"; then
      note "There is no Batocera arcade at batocera.local, but a RetroPie one answers at retropie.local."
      if ask "Install the web panel there (for RetroPie)?" y; then
        set_platform retropie; host=retropie.local
        break
      fi
    fi
    warn "Cannot reach the arcade at $host."
    note "Is it on, and in the same network as this computer? Batocera has SSH on unless it was turned off in"
    note "its settings. Its address: EmulationStation's Main Menu > Network Settings."
    note "Without SSH: switch the arcade off, put its boot drive (its SD card, or USB stick) in this computer,"
    note "then press Enter here. (If the computer offers to format a part of it then, say no: it is the arcade's system.)"
    [ "$YES" = 1 ] && exit 1
    answer=""
    read -r -p "    The arcade's address, or the folder of its boot drive (Enter: try $host again): " answer </dev/tty || exit 1
    [ -n "$answer" ] && [ -f "$answer/batocera-boot.conf" ] && to_batocera_card "$answer"
    [ -n "$answer" ] && host=$answer
    [ -z "$answer" ] && card=$(find_batocera_card) && to_batocera_card "$card"
  done
  while ! reachable "$host" "$SSH_PORT"; do
    # no RetroPie arcade by its usual name, but a Batocera one: offer that (asked only: --yes stops here as before)
    if [ "$BATOCERA" = 0 ] && [ -z "$ARCADE" ] && [ "$host" = retropie.local ] && [ "$YES" = 0 ] \
       && [ -f "$HERE/batocera/install.sh" ] && reachable batocera.local "$SSH_PORT"; then
      note "There is no RetroPie arcade at retropie.local, but a Batocera one answers at batocera.local."
      if ask "Install the web panel there (for Batocera)?" y; then
        set_platform batocera; host=batocera.local
        break
      fi
    fi
    warn "Cannot reach the arcade at $host."
    note "Is it on, and in the same network as this computer? And SSH must be on in the arcade, once:"
    note "RetroPie menu > RASPI-CONFIG > Interface Options > SSH. The RetroPie menu's SHOW IP shows its address."
    note "Without SSH: switch the arcade off, put its SD card in this computer, then press Enter here."
    note "(If the computer offers to format or initialize a part of the card then, say no: it is the arcade's system.)"
    [ "$YES" = 1 ] && exit 1
    answer=""
    read -r -p "    The arcade's address, or the folder of its SD card (Enter: try $host again): " answer </dev/tty || exit 1
    [ -n "$answer" ] && [ -f "$answer/cmdline.txt" ] && to_card "$answer"
    [ -n "$answer" ] && [ -f "$answer/batocera-boot.conf" ] && to_batocera_card "$answer"
    [ -n "$answer" ] && host=$answer
    [ -z "$answer" ] && card=$(find_card) && to_card "$card"
  done
  note "Found the arcade: $host"
  if [ "$BATOCERA" = 1 ]; then              # Batocera always has a sound server: no question about it
    INSTALL_FLAGS=""; [ "$MENU" = 0 ] && INSTALL_FLAGS="--no-menu"
  else
    ask_sound
  fi
  local flags="--here --yes $INSTALL_FLAGS"
  # on the arcade: unpack what this sends, (Windows line endings, if any, removed), install as root. An arcade
  # that runs the other system changes nothing: it reads what is sent and drops it (so the sending ends without
  # errors), then exit 5 (it runs Batocera) or 6 (it runs RetroPie). Any failure of the unpacking or the install
  # itself is exit 1, so that 3 to 6 only ever mean these checks
  remote=$(cat <<'EOF'
if [ -f /usr/share/batocera/batocera.version ]; then cat >/dev/null; exit 5; fi
d=$(mktemp -d) && trap 'rm -rf "$d"' EXIT &&
tar --warning=no-unknown-keyword --warning=no-timestamp -xf - -C "$d" &&
find "$d" -type f ! -name '*.png' -exec sed -i 's/\r$//' {} + &&
if sudo -n true 2>/dev/null; then sudo bash "$d/install.sh" FLAGS
else echo "The arcade user needs sudo without a password (RetroPie's pi has it)."; exit 3; fi || exit 1
EOF
)
  # Batocera: root already, no sudo; Windows line endings are removed from text files only
  [ "$BATOCERA" = 1 ] && remote=$(cat <<'EOF'
if [ ! -f /usr/share/batocera/batocera.version ]; then cat >/dev/null; [ -d /opt/retropie/configs/all ] && exit 6; exit 4; fi
d=$(mktemp -d) && trap 'rm -rf "$d"' EXIT &&
tar --warning=no-unknown-keyword --warning=no-timestamp -xf - -C "$d" &&
find "$d" -type f -exec env LC_ALL=C grep -Iq . {} \; -exec sed -i 's/\r$//' {} + &&
bash "$d/batocera/install.sh" FLAGS || exit 1
EOF
)
  remote=${remote//FLAGS/$flags}
  local opts=(-o StrictHostKeyChecking=accept-new -o ConnectTimeout=15 -p "$SSH_PORT")
  [ -n "$SSH_KEY" ] && opts+=(-i "$SSH_KEY")
  if [ -n "${ARCADE_SSH_OPTS:-}" ]; then          # more ssh options, e.g. for testing
    local extra; read -r -a extra <<<"$ARCADE_SSH_OPTS"; opts+=("${extra[@]}")
  fi
  say "Installing on the arcade ($SSH_USER@$host)"
  local send=(install.sh pi)
  if [ "$BATOCERA" = 1 ]; then
    [ -f "$HERE/batocera/install.sh" ] || die "batocera/ is missing next to this script."
    send+=(batocera)
    note "When asked, type the arcade's password (Batocera's default: linux). It stays invisible as you type."
  else
    note "When asked, type the arcade's password (RetroPie's default: raspberry). It stays invisible as you type."
  fi
  COPYFILE_DISABLE=1 tar -cf - --exclude=__pycache__ --exclude='*.pyc' -C "$HERE" "${send[@]}" \
    | ssh "${opts[@]}" "$SSH_USER@$host" "$remote" || rc=$?
  # signing in as the other system's user fails (Batocera has no pi, RetroPie refuses root): say so
  if [ "$USER_GIVEN" = 0 ] && [ "$BATOCERA" = 1 ]; then
    other=$'\n    If the arcade runs RetroPie, start the installer again and choose RetroPie.'
  elif [ "$USER_GIVEN" = 0 ]; then
    other=$'\n    If the arcade runs Batocera, start the installer again and choose Batocera.'
  fi
  case $rc in
    0)   ;;
    255) die "Could not sign in to the arcade as $SSH_USER (wrong password, or SSH refused the connection).$other" ;;
    3)   die "Installing needs sudo without a password for $SSH_USER on the arcade." ;;
    4)   die "The arcade at $host does not run Batocera." ;;
    5)   die "This arcade runs Batocera, not RetroPie. Start the installer again and choose Batocera." ;;
    6)   die "This arcade runs RetroPie, not Batocera. Start the installer again and choose RetroPie." ;;
    *)   die "The installation stopped with an error (see above)." ;;
  esac
  url="http://$(ipv4_of "$host")/"
  printf '\n%sThe web panel is installed: open %s in your browser.%s\n' "$B" "$url" "$N"
  if [ "$NO_BROWSER" = 0 ]; then
    if command -v xdg-open >/dev/null 2>&1; then xdg-open "$url" >/dev/null 2>&1 &
    elif command -v open >/dev/null 2>&1; then open "$url" >/dev/null 2>&1 &
    fi
  fi
  exit 0
}

# On a Batocera machine itself, batocera/install.sh does the work: everything differs there (no apt, no
# systemd, no sudo, everything kept in /userdata). This is also how updates and Repair get there.
if [ -f /usr/share/batocera/batocera.version ] && [ -z "$ARCADE" ] && [ -z "$SD_CARD" ]; then
  [ "$PLATFORM" = retropie ] && die "This machine runs Batocera, not RetroPie: leave out --retropie."
  printf '%sThis is Batocera %s.%s\n' "$B" "$(cut -d' ' -f1 /usr/share/batocera/batocera.version)" "$N"
  [ -f "$HERE/batocera/install.sh" ] || die "This copy of the panel cannot install on Batocera (batocera/install.sh is missing)."
  if [ "$UNINSTALL" = 1 ]; then
    ask "Remove the web panel from this machine?" y || exit 1
  else
    ask "Install the web panel for Batocera on this machine?" y || exit 1
  fi
  exec bash "$HERE/batocera/install.sh" "${ARGS[@]+"${ARGS[@]}"}"
fi

if [ "$HERE_ONLY" = 0 ] && { [ -n "$ARCADE" ] || [ ! -d "$CONFIGS/all" ]; }; then
  from_pc
fi

# ---------------------------------------------------------------------------------------------- on the arcade
[ "$(id -u)" -eq 0 ] || exec sudo bash "$0" "${ARGS[@]+"${ARGS[@]}"}"
backup_once() { [ -e "$1" ] && [ ! -e "$1.before-arcade-panel" ] && cp -p "$1" "$1.before-arcade-panel"; return 0; }
systemd_up() { [ -d /run/systemd/system ]; }

# ---------------------------------------------------------------------------------------------- checks
[ -d "$PI/opt/arcade-panel" ] || die "Run this from the project folder (no pi/opt/arcade-panel next to $0)."
[ -d "$CONFIGS/all" ] || die "RetroPie does not seem to be installed here ($CONFIGS/all is missing)."
[ "$PLATFORM" = batocera ] && die "This machine runs RetroPie, not Batocera: leave out --batocera."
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

# ---------------------------------------------------------------------------------------------- update safety
# An update first saves the panel as it is (a snapshot), then replaces its files one by one, each written next
# to its place and renamed over it (a power cut leaves the old file or the new one, never half of one). If the
# install fails after that, or the panel does not answer once restarted, the snapshot is put back. If it is cut
# off (power, a restart), arcade-panel-recover.service puts it back at the next start. A cut-off package install
# is finished there too (dpkg --configure -a).
SNAP=$STATE/rollback

dest_of() {   # where the file pi/$1 goes on this machine; fails when it is not installed here
  case "$1" in
    home/pi/pad.py) return 1 ;;                            # a developer's test tool
    home/pi/.config/wireplumber/*)                         # PipeWire's headphone-jack volume setting
      dpkg -s wireplumber >/dev/null 2>&1 || return 1
      printf '%s\n' "$RP_HOME/${1#home/pi/}" ;;
    home/*) return 1 ;;
    etc/avahi/*) [ -d /etc/avahi ] || return 1             # the app finds the arcade through Avahi, if it runs
      printf '/%s\n' "$1" ;;
    *) printf '/%s\n' "$1" ;;
  esac
}

place() {     # place SRC DST MODE OWNER GROUP: replace DST in one step; an unchanged file is left as it is
  if cmp -s "$1" "$2"; then
    chmod "$3" "$2" && chown "$4:$5" "$2"
  else
    install -D -m "$3" -o "$4" -g "$5" "$1" "$2.arcade-new" && mv -f "$2.arcade-new" "$2"
  fi
}

panel_files() {   # every file of pi/ that installs here, as "SOURCE<tab>DESTINATION"
  local src dst
  while IFS= read -r -d '' src; do
    dst=$(dest_of "${src#"$PI/"}") || continue
    printf '%s\t%s\n' "$src" "$dst"
  done < <(find "$PI" -type f ! -path '*/__pycache__/*' ! -name '*.pyc' ! -name '*.arcade-new' -print0 | sort -z)
}

take_snapshot() {   # the panel as it is now, before anything of it is replaced
  local old dst
  old=$(head -1 /opt/arcade-panel/VERSION 2>/dev/null || true)
  case "$old" in ''|'$Format'*) old="" ;; esac
  rm -rf "$SNAP.new" && mkdir -p "$SNAP.new" && chmod 700 "$SNAP.new"
  : > "$SNAP.new/replaced.txt"; : > "$SNAP.new/added.txt"
  while IFS=$'\t' read -r _ dst; do
    if [ -e "$dst" ]; then printf '%s\n' "${dst#/}" >> "$SNAP.new/replaced.txt"; else printf '%s\n' "${dst#/}" >> "$SNAP.new/added.txt"; fi
  done < <(panel_files)
  for dst in /etc/sudoers.d/arcade-panel /etc/systemd/system/mediamtx.service.d/user.conf "$RP_HOME/RetroPie/retropiemenu/webpanel.sh"; do
    [ -e "$dst" ] && printf '%s\n' "${dst#/}" >> "$SNAP.new/replaced.txt"
  done
  tar -cpf "$SNAP.new/files.tar" -C / -T "$SNAP.new/replaced.txt" || return 1
  [ -d "$STATE/installed" ] && cp -a "$STATE/installed" "$SNAP.new/installed"
  printf '%s\n' "$old" > "$SNAP.new/version"
  # how to put it back: written now, so it is this install's own, whatever state the update leaves behind
  cat > "$SNAP.new/restore.sh" <<'EOF'
#!/bin/bash
# Puts the web panel back as it was before an update (install.sh made this snapshot first).
#   restore.sh failed|manual   now, restarting the panel's services
#   restore.sh boot            at start-up, before the services start (arcade-panel-recover.service)
set -u
why=${1:-manual}
SNAP=$(cd "$(dirname "$0")" && pwd)
STATE=$(dirname "$SNAP")
step() {
  echo "    $2"
  [ -n "${ARCADE_PANEL_PROGRESS:-}" ] && { printf '%s\t%s\n' "$1" "$2" > "$ARCADE_PANEL_PROGRESS.part" && mv -f "$ARCADE_PANEL_PROGRESS.part" "$ARCADE_PANEL_PROGRESS"; } 2>/dev/null
  return 0
}
up() { [ -d /run/systemd/system ]; }
step 20 "Putting back the previous version's files"
while IFS= read -r f; do                     # what the update added
  [ -n "$f" ] || continue
  case "$f" in etc/systemd/system/*.service) up && systemctl disable -q "$(basename "$f")" 2>/dev/null ;; esac
  rm -f "/$f"
done < "$SNAP/added.txt"
tar -xpf "$SNAP/files.tar" -C / || { echo "xx  Putting back the files failed." >&2; exit 1; }
rm -rf "$STATE/installed"
[ -d "$SNAP/installed" ] && cp -a "$SNAP/installed" "$STATE/installed"
if up; then
  systemctl daemon-reload
  if [ "$why" != boot ]; then                # at start-up the services have not started yet
    step 70 "Restarting the panel"
    systemctl restart arcade-firewall mediamtx arcade-control
    systemctl restart caddy
  fi
fi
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
  if [ "$rc" != 0 ] && [ -e "$SNAP/PENDING" ]; then
    say "Putting back the previous version"
    if bash "$SNAP/restore.sh" failed; then
      note "the update did not work out: the previous version ($(cut -f2 "$STATE/update.rollback")) is back"
    else
      warn "Putting back the previous version failed. Run the installer again from a PC."
    fi
  fi
  exit "$rc"
}

# ---------------------------------------------------------------------------------------------- uninstall
uninstall() {
  say "Removing the arcade web panel"
  if systemd_up; then
    systemctl disable --now -q arcade-control arcade-capture mediamtx arcade-firewall wifi-keepalive arcade-panel-recover 2>/dev/null || true
  fi
  if [ -e "$STATE/caddy-installed-by-panel" ]; then
    systemd_up && systemctl disable --now -q caddy 2>/dev/null || true
    rm -f /usr/local/bin/caddy /etc/systemd/system/caddy.service /etc/caddy/Caddyfile "$STATE/caddy-installed-by-panel"
    rmdir /etc/caddy 2>/dev/null || true
  elif [ -e /etc/caddy/Caddyfile.before-arcade-panel ]; then
    mv /etc/caddy/Caddyfile.before-arcade-panel /etc/caddy/Caddyfile
    systemd_up && systemctl try-restart caddy 2>/dev/null || true
  fi
  rm -rf /opt/arcade-panel /etc/mediamtx /etc/systemd/system/mediamtx.service.d \
         "$STATE/rollback" "$STATE/rollback.kept" "$STATE/installed" "$STATE/update" "$STATE"/update.*
  [ -e "$STATE/mediamtx-installed-by-panel" ] && rm -rf /opt/mediamtx "$STATE/mediamtx-installed-by-panel"
  rm -f /usr/local/bin/arcade-capture.sh /usr/local/bin/arcade-capture-run.sh /usr/local/bin/arcade-panel-passwd \
        /usr/local/bin/wifi-keepalive.sh /usr/local/sbin/arcade-firewall.sh /usr/local/sbin/arcade-panel-recover \
        /etc/default/arcade-panel.example \
        /etc/systemd/system/{arcade-control,arcade-capture,arcade-firewall,mediamtx,wifi-keepalive,arcade-panel-recover}.service \
        /etc/sudoers.d/arcade-panel "$RP_HOME/RetroPie/retropiemenu/webpanel.sh" /etc/avahi/services/retropie-web.service
  # the launch hook lines button combinations added (the scripts may hold the owner's own lines: only ours go)
  for HOOK in "$CONFIGS/all/runcommand-onstart.sh" "$CONFIGS/all/runcommand-onend.sh"; do
    [ -f "$HOOK" ] && sed -i '/# arcade-panel: button combinations$/d' "$HOOK"
  done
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
  note "kept: the installed packages, RetroArch's network-control settings and the DualShock for PlayStation games"
  exit 0
}
[ "$UNINSTALL" = 1 ] && uninstall

echo "Arcade web panel: installing for RetroPie user '$RP_USER' ($PRETTY_NAME, $ARCH)"
mkdir -p "$STATE"
REBOOT=0; ADMIN_CREATED=0; SOUND=""

# ---------------------------------------------------------------------------------------------- packages
step 1 "Packages"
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
if [ -n "$(ls -A /var/lib/dpkg/updates 2>/dev/null)" ]; then      # apt refuses to run until this is done
  note "a package install was cut off earlier: finishing it (dpkg --configure -a)"
  DEBIAN_FRONTEND=noninteractive dpkg --force-confold --configure -a >>/tmp/arcade-panel-apt.log 2>&1 \
    || warn "dpkg --configure -a reported problems (log: /tmp/arcade-panel-apt.log)"
fi
touch "$STATE/update.packages"            # while it is there, a cut-off install is finished at the next start
progress 2 "Packages: updating the package list"
apt-get -o APT::Status-Fd=3 update -q >/tmp/arcade-panel-apt.log 2>&1 3> >(apt_progress 2 16 "Packages" "Packages: updating the package list") \
  || { tail -5 /tmp/arcade-panel-apt.log; warn "apt-get update reported problems (above)"; }
PKGS=(ffmpeg python3 python3-aiohttp python3-evdev python3-bcrypt python3-pil iptables curl ca-certificates dialog qrencode)
note "installing: ${PKGS[*]}"
progress 16 "Packages: installing"
apt-get -o APT::Status-Fd=3 install "${APT_OPTS[@]}" --no-install-recommends "${PKGS[@]}" >>/tmp/arcade-panel-apt.log 2>&1 \
  3> >(apt_progress 16 50 "Packages") \
  || { tail -15 /tmp/arcade-panel-apt.log; die "Installing packages failed (log: /tmp/arcade-panel-apt.log)."; }

# sound in the stream needs a sound server (PipeWire or PulseAudio); RetroPie's own images run plain ALSA
if dpkg -s pipewire-pulse >/dev/null 2>&1; then
  SOUND=pipewire
elif dpkg -s pulseaudio >/dev/null 2>&1; then
  SOUND=pulseaudio
else
  if [ "$WITH_SOUND" = 0 ]; then
    note "Sound in the stream needs a sound server. RetroPie leaves PulseAudio out on purpose, because it costs"
    note "some performance; without it the stream has no sound (the speaker volume control still works)."
  fi
  if [ "$WITH_SOUND" = 1 ] || { [ "$WITH_SOUND" = 0 ] && ask "Install PulseAudio for sound in the stream?" n; }; then
    progress 50 "PulseAudio: installing"
    apt-get -o APT::Status-Fd=3 install "${APT_OPTS[@]}" pulseaudio pulseaudio-utils >>/tmp/arcade-panel-apt.log 2>&1 \
      3> >(apt_progress 50 54 "PulseAudio") || die "Installing PulseAudio failed (log: /tmp/arcade-panel-apt.log)."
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
  progress 54 "Caddy: installing"
  apt-get -o APT::Status-Fd=3 install "${APT_OPTS[@]}" caddy >>/tmp/arcade-panel-apt.log 2>&1 3> >(apt_progress 54 57 "Caddy") \
    || die "Installing Caddy failed."
else
  note "no caddy package here: installing Caddy $CADDY_VERSION from its official release"
  progress 54 "Caddy: downloading"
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
  progress 57 "MediaMTX: downloading"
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
rm -f "$STATE/update.packages"

step 60 "Panel files"
if [ -e /opt/arcade-panel/control.py ]; then   # an update: keep the panel as it is, to put it back if need be
  take_snapshot || die "Could not save the current version before updating (is the disk full?)."
  trap undo_on_failure EXIT
  trap 'exit 143' TERM INT HUP
  note "saved the current version (to put back if the update fails)"
fi
backup_once /etc/caddy/Caddyfile
backup_once /etc/mediamtx/mediamtx.yml
n=0
while IFS=$'\t' read -r src dst; do
  rel=${src#"$PI/"}
  case "$rel" in
    home/*) place "$src" "$dst" 644 "$RP_USER" "$RP_GROUP" || die "Could not write $dst." ;;
    opt/arcade-panel/control.py|opt/arcade-panel/menu/arcade-panel-menu|opt/arcade-panel/menu/*.sh|usr/local/bin/*|usr/local/sbin/*)
      place "$src" "$dst" 755 root root || die "Could not write $dst." ;;
    *) place "$src" "$dst" 644 root root || die "Could not write $dst." ;;
  esac
  n=$((n + 1))
done < <(panel_files)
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
step 68 "RetroPie settings"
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
# PlayStation games: a DualShock (analog sticks, L3 / R3) for the browser controllers, unless a type is chosen
python3 /opt/arcade-panel/control.py --psx-dualshock | sed 's/^/    /'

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
step 78 "Accounts"
COUNT=$(python3 -c 'import sys; sys.path.insert(0, "/opt/arcade-panel"); import accounts; print(len(accounts.read()))')
if [ "$COUNT" = 0 ]; then
  /usr/local/bin/arcade-panel-passwd --default-admin | sed 's/^/    /'
  ADMIN_CREATED=1
else
  note "keeping the existing accounts: $(/usr/local/bin/arcade-panel-passwd --list | awk '{print $1}' | paste -sd' ')"
fi

# ---------------------------------------------------------------------------------------------- menu entry
if [ "$MENU" = 1 ]; then
  step 82 "RetroPie menu"
  MENU_DIR="$RP_HOME/RetroPie/retropiemenu"
  if [ -d "$MENU_DIR" ]; then
    [ -e "$MENU_DIR/webpanel.sh" ] || MENU_NEW=1         # an update finds it there already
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
                  ("image", "/opt/arcade-panel/menu/webpanel.png")):   # a PNG: EmulationStation shows an SVG
                                                                      # only after drawing it twice (it flickers)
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
    if [ "${MENU_NEW:-0}" = 1 ]; then
      note "\"Web Panel\" added to the RetroPie menu (shows after EmulationStation restarts)"
    else
      note "\"Web Panel\" is in the RetroPie menu"
    fi
  else
    warn "No RetroPie menu folder ($MENU_DIR): skipped the menu entry."
  fi
fi

# ---------------------------------------------------------------------------------------------- services
say "Services"; progress 86 "Services: restarting the panel"
if systemd_up; then
  systemctl daemon-reload
  systemctl enable -q mediamtx arcade-control arcade-firewall caddy arcade-panel-recover
  systemctl restart arcade-firewall mediamtx arcade-control
  systemctl restart caddy                    # last: its sign-in check asks arcade-control
  progress 93 "Services: checking that the panel answers"
  panel_answers 90 || die "The web panel did not answer after its restart."
  if ip route show default 2>/dev/null | grep -q " dev wlan"; then
    systemctl enable -q --now wifi-keepalive && note "on Wi-Fi: wifi-keepalive keeps the radio awake (lower delay)"
  fi
  for u in arcade-control mediamtx caddy; do note "$u: $(systemctl is-active "$u")"; done
else
  warn "systemd is not running here (a container?): the services were installed but not started."
fi

# ---------------------------------------------------------------------------------------------- done
rm -f "$SNAP/PENDING"; rm -rf "$SNAP.kept"; trap - EXIT TERM INT HUP   # from here on the update counts as done
if [ "$HERE" != "$STATE/installed" ]; then  # this release, for "Repair" (the RetroPie menu, Admin Panel > System)
  rm -rf "$STATE/installed.new" && mkdir -p "$STATE/installed.new" \
    && tar -C "$HERE" --exclude=./.git --exclude=./local -cf - . | tar -C "$STATE/installed.new" -xf - \
    && chmod 755 "$STATE/installed.new/install.sh" \
    && rm -rf "$STATE/installed" && mv "$STATE/installed.new" "$STATE/installed" \
    || warn "Could not keep a copy of this release for Repair."
fi
step 100 "Done"
IP=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9.]+$' | grep -v '^172\.17\.' | head -1 || true)
note "Open the panel in a browser:  http://${IP:-$(hostname).local}/"   # the address: see arcade-panel-menu
[ "$ADMIN_CREATED" = 1 ] && note 'Sign in as "admin" with the password "admin"; you will be asked to choose your own.'
[ "$SOUND" = none ] && note "The stream has no sound (no sound server); run this again to add PulseAudio for it."
if [ -z "${ARCADE_FROM_CARD:-}" ]; then   # (from the SD card, EmulationStation has not started yet)
  [ "$REBOOT" = 1 ] && note "Restart the arcade for the display driver change (EmulationStation: Start > Quit > Restart System)."
  [ "${MENU_NEW:-0}" = 1 ] && note "In EmulationStation: Start > Quit > Restart EmulationStation shows Web Panel in the RetroPie menu."
fi
exit 0
