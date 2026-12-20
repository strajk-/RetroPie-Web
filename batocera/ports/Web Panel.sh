#!/bin/bash
# "Web Panel" in Batocera's Ports: the arcade web panel's address (with a QR code for phones), its users, updates
# (put back, repair) and restarts, on the TV. Put here by the panel's installer (batocera/install.sh; --no-menu
# leaves it out). The menu itself is /userdata/system/retropie-web/bin/webpanel-menu.py; Web Panel.sh.keys next to
# this file lets the controllers (players 1 to 4) work it. Hotkey + Start quits it, like any game.
BASE=/userdata/system/retropie-web
[ -f "$BASE/bin/webpanel-menu.py" ] || exit 0
export DISPLAY=${DISPLAY:-:0}
export LANG=en_US.UTF-8              # (xterm shows the QR code's block characters only with a UTF-8 locale)
exec xterm -fullscreen -u8 -fa "DejaVu Sans Mono" -fs 16 -bg black -fg white +sb -title "Web Panel" \
  -e /bin/bash -c '. /userdata/system/retropie-web/etc/env.sh && exec python3 "$ARCADE_BASE/bin/webpanel-menu.py"'
