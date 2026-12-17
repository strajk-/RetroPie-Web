#!/bin/bash
# A game started from the web panel's game list. control.py types this into the console EmulationStation was
# started from (after closing EmulationStation):  bash /opt/arcade-panel/play.sh '<the system's command>'
# It runs the game; when the game ends it runs the next one if the panel queued one in the meantime (Play
# pressed while a game was running), so switching games needs no EmulationStation in between; then it starts
# EmulationStation again, as the game's own launch from EmulationStation would end.
next=/tmp/arcade-panel-next-game          # written by the panel (owned by this user); older than a minute: ignored
cmd=$1
while [ -n "$cmd" ]; do
  clear
  bash -c "$cmd"
  cmd=
  if [ -f "$next" ] && [ $(( $(date +%s) - $(stat -c %Y "$next") )) -lt 60 ]; then
    cmd=$(cat "$next")
  fi
  rm -f "$next"
done
clear
exec emulationstation
