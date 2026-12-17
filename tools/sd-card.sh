#!/bin/bash
# The arcade's side of installing the web panel from its SD card, for people who would rather not use SSH.
#
# On a PC, install.cmd / install.sh put the panel on the card's boot partition (the drive the PC shows: folder
# arcade-panel/, with this script as sd-card.sh) and add a one-time command to the card's cmdline.txt, the way
# Raspberry Pi Imager applies its first-start settings. Then, when the arcade starts with the card:
#
#   sd-card.sh boot      runs once, before the usual start-up (systemd.run= in cmdline.txt): takes that command
#                        out of cmdline.txt again, copies the panel to the system, sets up the next step and
#                        restarts the arcade. It makes no other change.
#   sd-card.sh install   runs at the next start, once the network is up, before EmulationStation
#                        (arcade-panel-card-install.service): runs install.sh, showing its progress on the screen,
#                        then removes itself and restarts the arcade if the display driver changed.
#                        If it fails (no internet?) it tries again at the next start, three times in all, and
#                        leaves its log on the card (arcade-panel-install.log).
set -u

STAGE=/var/lib/arcade-panel/card-install
UNIT=arcade-panel-card-install.service
TRIES=3

boot_dir() {     # the boot partition: /boot/firmware since Raspberry Pi OS 12 (its /boot/cmdline.txt is a pointer)
  local b
  for b in /boot/firmware /boot; do
    [ -f "$b/cmdline.txt" ] && [ -f "$b/config.txt" ] && { echo "$b"; return 0; }
  done
  return 1
}

# ---------------------------------------------------------------------------------------------- first start
boot_stage() {
  local dir boot line trigger
  dir=$(cd "$(dirname "$0")" && pwd)
  boot=$(dirname "$dir")
  echo
  echo "Arcade web panel: getting ready to install it. The arcade restarts in a moment."

  # 1. the one-time command out of cmdline.txt, first: whatever happens next, the arcade starts normally again
  line=$(head -n 1 "$boot/cmdline.txt" | tr -d '\r')
  trigger=$(tr -d '\r\n' < "$dir/trigger" 2>/dev/null || true)
  [ -n "$trigger" ] && line=${line//" $trigger"/}
  case "$line" in             # not the exact text the PC added (edited since?): everything from systemd.run= on
    *systemd.run=*arcade-panel*) line=$(printf '%s\n' "$line" | sed 's/ systemd\.run=.*//') ;;
  esac
  if ! { printf '%s\n' "$line" > "$boot/cmdline.txt.new" && mv -f "$boot/cmdline.txt.new" "$boot/cmdline.txt"; }; then
    echo "!! Could not change $boot/cmdline.txt. Put the SD card in a PC and replace cmdline.txt on it"
    echo "!! with arcade-panel/cmdline.txt.before (the copy made before the panel was added)."
    echo "!! The arcade switches itself off in a minute."
    sleep 60
    exit 1                    # systemd switches off (FailureAction) rather than restarting into this again
  fi
  sync

  # 2. the panel onto the system, 3. its installation at the next start
  if rm -rf "$STAGE" && mkdir -p "$STAGE" && cp -R "$dir/." "$STAGE/" \
     && find "$STAGE" -type f ! -name '*.png' -exec sed -i 's/\r$//' {} + && rm -f "$STAGE/tries" \
     && cat > "/etc/systemd/system/$UNIT" <<EOF
# Installs the arcade web panel that a PC put on the SD card; removes itself when done (see $STAGE/sd-card.sh).
[Unit]
Description=Install the arcade web panel from the SD card
After=network-online.target
Wants=network-online.target
Before=getty@tty1.service
ConditionPathExists=$STAGE/sd-card.sh

[Service]
Type=oneshot
ExecStart=/bin/bash $STAGE/sd-card.sh install
StandardInput=null
StandardOutput=tty
TTYPath=/dev/tty1
TimeoutStartSec=infinity

[Install]
WantedBy=multi-user.target
EOF
  then
    mkdir -p /etc/systemd/system/multi-user.target.wants
    ln -sf "../$UNIT" "/etc/systemd/system/multi-user.target.wants/$UNIT"
    rm -rf "$dir"             # the card's copy (this script is read whole already: see the end)
    rm -f "$boot/arcade-panel-install.log"
  else
    echo "!! Could not copy the panel from the card (is the system full?). The arcade starts normally."
    echo "Copying the panel from the card to $STAGE failed (is the system full?)." > "$boot/arcade-panel-install.log"
    rm -rf "$STAGE"
    sleep 20
  fi
  sync
  exit 0                      # systemd restarts the arcade (systemd.run_success_action=reboot)
}

# ---------------------------------------------------------------------------------------------- next start
online() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsI --max-time 8 https://github.com >/dev/null 2>&1
  else
    getent hosts github.com >/dev/null 2>&1
  fi
}

show_address() {
  local ip url        # the number address, not the .local name (see arcade-panel-menu)
  ip=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9.]+$' | grep -v '^172\.17\.' | head -1 || true)
  url="http://${ip:-$(hostname).local}/"
  echo "  Open the panel in a browser on a phone, tablet or PC in the same network:  $url"
  echo '  Sign in as "admin" with the password "admin" (unless you had the panel before); you then choose your own.'
  echo "  The RetroPie menu's Web Panel entry shows this address again, with a QR code."
  if command -v qrencode >/dev/null 2>&1; then
    echo
    qrencode -t ANSI -m 2 "$url" 2>/dev/null | sed 's/^/  /'
  fi
}

install_stage() {
  local boot log tries rc=0 before="" after="" options=() i
  boot=$(boot_dir || true)
  log=/var/log/arcade-panel-install.log
  printf '\033[2J\033[H'
  echo "======================================================================================"
  echo "  Installing the arcade web panel (put on the SD card from a PC)."
  echo "  This takes a few minutes and needs the internet. Please leave the arcade on."
  echo "======================================================================================"

  tries=$(cat "$STAGE/tries" 2>/dev/null || echo 0)
  tries=$((tries + 1))
  echo "$tries" > "$STAGE/tries"

  if ! online; then
    echo
    echo "Waiting for the network..."
    for i in $(seq 1 30); do online && break; sleep 5; done
  fi
  if online; then
    systemctl stop apt-daily.service apt-daily-upgrade.service 2>/dev/null || true   # they would hold apt's lock
    [ -n "$boot" ] && before=$(cksum < "$boot/config.txt")
    read -r -a options < "$STAGE/options" 2>/dev/null || options=()
    ARCADE_FROM_CARD=1 bash "$STAGE/install.sh" --here --yes "${options[@]+"${options[@]}"}" 2>&1 | tee "$log"
    rc=${PIPESTATUS[0]}
  else
    echo "The arcade has no internet connection, which the installation needs." | tee "$log"
    echo "(Its network settings: RetroPie menu > WIFI, or plug in a network cable.)" | tee -a "$log"
    rc=1
  fi

  echo
  if [ "$rc" = 0 ]; then
    rm -f "/etc/systemd/system/multi-user.target.wants/$UNIT" "/etc/systemd/system/$UNIT"
    [ -n "$boot" ] && rm -f "$boot/arcade-panel-install.log"
    [ -n "$boot" ] && after=$(cksum < "$boot/config.txt")
    echo "======================================================================================"
    echo "  The arcade web panel is installed."
    echo "======================================================================================"
    show_address
    rm -rf "$STAGE"           # this script included (read whole already: see the end)
    sync
    echo
    if [ "$before" != "$after" ]; then
      echo "The arcade restarts in 90 seconds, to switch to the display driver the stream needs."
      sleep 90
      systemctl --no-block reboot
    else
      echo "EmulationStation starts in 90 seconds."
      sleep 90
    fi
  else
    [ -n "$boot" ] && cp "$log" "$boot/arcade-panel-install.log" 2>/dev/null
    echo "!! The installation did not finish (try $tries of $TRIES); see the messages above."
    if [ "$tries" -ge "$TRIES" ]; then
      rm -f "/etc/systemd/system/multi-user.target.wants/$UNIT" "/etc/systemd/system/$UNIT"
      rm -rf "$STAGE"
      echo "!! It will not try again. Run the installer on a PC once more when the problem is solved."
    else
      echo "!! It tries again the next time the arcade starts."
    fi
    [ -n "$boot" ] && echo "!! Its messages are on the SD card too: arcade-panel-install.log."
    sync
    echo "EmulationStation starts in 60 seconds."
    sleep 60
  fi
  exit 0                      # on to EmulationStation (or the restart)
}

# bash reads a script as it runs it: this last command is read whole before either step starts, so they can
# delete this file
case "${1:-}" in
  boot)    boot_stage ;;
  install) install_stage ;;
  *)       sed -n '2,/^set -u/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 2 ;;
esac
