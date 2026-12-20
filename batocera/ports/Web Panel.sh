#!/bin/bash
# "Web Panel" in Batocera's Ports: the arcade web panel's address (with a QR code for phones), its users, updates
# (put back, repair) and restarts, on the TV. Put here by the panel's installer (batocera/install.sh; --no-menu
# leaves it out). The menu itself is /userdata/system/retropie-web/bin/webpanel-menu.py; Web Panel.sh.keys next to
# this file says what the controllers' buttons do there: Batocera applies it to the controllers there at the start
# (players 1 to 4), the menu to the others, also to one plugged in while it is open. Hotkey + Start quits it, like
# any game.
# It runs full screen in xterm (Batocera's PC, Pi 4 and Pi 5 images have it, the Pis through labwc's Xwayland).
# The Pi 3's image has labwc without Xwayland, so no xterm: there bin/webpanel-term.py draws the same terminal with
# pygame, a Wayland window like EmulationStation's.
BASE=/userdata/system/retropie-web
[ -f "$BASE/bin/webpanel-menu.py" ] || exit 0
export WEBPANEL_KEYS="$0.keys"
export LANG=en_US.UTF-8              # (the QR code's block characters show only with a UTF-8 locale)
MENU='. /userdata/system/retropie-web/etc/env.sh && exec python3 "$ARCADE_BASE/bin/webpanel-menu.py"'
if command -v xterm >/dev/null 2>&1; then
  export DISPLAY=${DISPLAY:-:0}
  exec xterm -fullscreen -u8 -fa "DejaVu Sans Mono" -fs 16 -bg black -fg white +sb -title "Web Panel" \
    -e /bin/bash -c "$MENU"
fi
if [ -S /var/run/wayland-0 ]; then   # labwc's (as /etc/profile.d/04-labwc.sh says), for a start without its settings
  export WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-wayland-0} XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/var/run}
fi
exec python3 "$BASE/bin/webpanel-term.py" /bin/bash -c "$MENU"
