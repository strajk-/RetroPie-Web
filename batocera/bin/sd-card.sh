#!/bin/bash
# The Batocera side of installing the web panel from the arcade's boot drive (its SD card, or a PC's USB stick or
# disk), for people who would rather not use SSH: what tools/sd-card.sh is on RetroPie.
#
# On a PC, install.cmd / install.sh put the release on the drive's BATOCERA partition (folder retropie-web/, which
# is /boot/retropie-web on the arcade) and a small /boot/postshare.sh that runs this script. Batocera runs
# /boot/postshare.sh at every start, once /userdata is mounted (S12populateshare), before EmulationStation starts.
# Then:
#
#   sd-card.sh boot      (from /boot/postshare.sh) copies the release to /userdata, puts the progress screen in
#                        place (below) and starts the next step in the background, so the start goes on as usual;
#                        a postshare.sh of the user's own, if there was one, still runs right after it
#   sd-card.sh install   waits for the start-up to finish and for the network (5 minutes at most), runs
#                        batocera/install.sh, then takes itself and the release off the drive again, putting back the
#                        user's own postshare.sh. If it fails (no internet?) it tries again at the next start, three
#                        times in all, and leaves its log on the drive (retropie-web-install.log).
#   sd-card.sh clean     (from batocera/install.sh, at every install, update and repair) takes away what an install
#                        from the drive left behind when the arcade was switched off before it ended (the progress
#                        screen and its hidden entry in Pygame); nothing while an install from the drive is due or
#                        runs. "clean uninstall" (from --uninstall) also when one is due.
#
# On the screen, full screen as on RetroPie: each step as it runs and how long it has been running, the wait for the
# network and how long it still waits, then the panel's address with a QR code and how to sign in, or what went
# wrong. That is install-screen.py, a hidden game in Batocera's Pygame system (/userdata/roms/pygame/
# retropie-web-install.pygame, put there before EmulationStation reads its game lists), started through
# EmulationStation's API as soon as EmulationStation runs (its API cannot start scripts in Ports). EmulationStation
# treats it as a game: it ignores the controllers meanwhile and comes back when it ends. It never opens over a game:
# it waits until that ends. Where it cannot be shown, EmulationStation shows the current step as a notification
# every 10 seconds, and the result in a message box; so it does when someone closed the screen with Hotkey + Start,
# and when the screen seems stuck: started but not drawn within a minute, or still there half a minute after it
# should have closed itself on the result. EmulationStation then ends it (its /emukill).
# Its log: /userdata/system/logs/retropie-web-install.log.
set -u
umask 022

BOOT=/boot
CARD=$BOOT/retropie-web                  # the release, as the PC put it there
HOOK=$BOOT/postshare.sh
HOOK_MARK="# RetroPie-Web: installs the web panel"
CARD_LOG=$BOOT/retropie-web-install.log
BASE=/userdata/system/retropie-web
STAGE=$BASE/card                         # the release, copied from the drive (on /userdata, Unix line endings)
TRIES_FILE=$BASE/card-tries
TRIES=3
LOG=/userdata/system/logs/retropie-web-install.log
ES=http://127.0.0.1:1234
NET_WAIT=300                             # seconds it waits for the internet
SCREEN_DIR=/userdata/roms/pygame
SCREEN=$SCREEN_DIR/retropie-web-install.pygame
SCREEN_LIST_MADE=$BASE/card-pygame-list  # there: Pygame's gamelist.xml was made for the screen alone
SCREEN_RECOVERY=/userdata/system/configs/emulationstation/recovery/pygame
RUN=/var/run/retropie-web-card           # what the screen shows (status) and what it saw (screen)
STATUS=$RUN/status
RESULT_WAIT=10800                        # seconds the result waits for a game to end, or for EmulationStation
ES_GONE_WAIT=600                         # ... when EmulationStation is not running at all (no screen?)
SHOWN_WAIT=60                            # seconds the screen may take to draw, once EmulationStation started it
RESULT_LATE=30                           # seconds it may stay on the result past closing by itself (result_seconds)

boot_rw() { mount -o remount,rw "$BOOT" 2>/dev/null; }
boot_ro() { sync; mount -o remount,ro "$BOOT" 2>/dev/null || true; }

# ---------------------------------------------------------------------------------------------- the screen
# screen_list add|remove: the screen's entry in Pygame's gamelist.xml, hidden (so it is not in the list on the screen,
# nor on the panel's Games page). The rest of the file stays as it is, byte for byte, unless EmulationStation saved the
# file in between (it does after the screen ran, with its play count): then the entry is taken out of what it saved.
screen_list() {
  python3 -I - "$SCREEN_DIR/gamelist.xml" "${SCREEN##*/}" "$1" "$SCREEN_LIST_MADE" <<'EOF'
import os, sys, xml.etree.ElementTree as ET
path, name, what, made = sys.argv[1:5]
mine = ("./" + name, os.path.join(os.path.dirname(path), name))
block = ("\t<game>\n\t\t<path>%s</path>\n\t\t<name>Installing the web panel</name>\n\t\t<hidden>true</hidden>\n"
         "\t\t<desc>RetroPie-Web: the progress of its installation from the boot drive. It removes itself when "
         "done.</desc>\n\t</game>\n" % mine[0])


def write(text):
    with open(path + ".arcade-new", "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(text)
    os.replace(path + ".arcade-new", path)


def without_mine(text):         # the file as EmulationStation saved it, without the entry
    root = ET.fromstring(text)
    games = [g for g in root.findall("game") if g.findtext("path") in mine]
    for g in games:
        root.remove(g)
    tree = ET.ElementTree(root)
    ET.indent(tree, "\t")
    return bool(games), root, '<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


text = None
if os.path.exists(path):
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
        text = f.read()
if what == "add":
    if text is None:
        open(made, "w").close()
        write('<?xml version="1.0"?>\n<gameList>\n' + block + "</gameList>\n")
    elif not any(g.findtext("path") in mine for g in ET.fromstring(text).findall("game")):
        end = text.rfind("</gameList>")
        if end >= 0:
            write(text[:end] + block + text[end:])
        else:                   # (an empty <gameList/>)
            write('<?xml version="1.0"?>\n<gameList>\n' + block + "</gameList>\n")
elif text is not None:
    if block in text:
        text = text.replace(block, "")
        root = ET.fromstring(text)
    else:
        found, root, text = without_mine(text)
        if not found:
            sys.exit(0)
    if not root.findall("game") and os.path.exists(made):
        os.remove(path)         # the screen's alone: the file was made for it
        os.remove(made)
    else:
        write(text)
EOF
}

screen_add() {      # (at boot, before EmulationStation reads its game lists)
  [ -f "$STAGE/batocera/bin/install-screen.py" ] || return 0
  if mkdir -p "$SCREEN_DIR" && cp -f "$STAGE/batocera/bin/install-screen.py" "$SCREEN.new" \
     && mv -f "$SCREEN.new" "$SCREEN" && screen_list add; then
    return 0
  fi
  echo "$(date '+%F %T') could not put the progress screen in $SCREEN_DIR: EmulationStation's notifications instead" >>"$LOG"
  rm -f "$SCREEN" "$SCREEN.new"
}

screen_remove() {
  rm -f "$SCREEN" "$SCREEN.new" "$SCREEN_RECOVERY/retropie-web-install.xml"
  rmdir "$SCREEN_RECOVERY" 2>/dev/null
  if grep -qF "${SCREEN##*/}" "$SCREEN_DIR/gamelist.xml" 2>/dev/null; then
    screen_list remove || echo "--  could not take the progress screen out of $SCREEN_DIR/gamelist.xml"
  fi
}

drive_install_runs() {   # "sd-card.sh install" runs (this release's or another's)
  local f
  for f in $(grep -lsaF sd-card.sh /proc/[0-9]*/cmdline); do
    case "$({ tr '\0' ' ' < "$f"; } 2>/dev/null)" in *"sd-card.sh install "*) return 0 ;; esac   # (gone: grep itself)
  done
  return 1
}

clean() {          # clean [uninstall]: the screen, if an install from the drive left it behind (see the top)
  local i
  [ "${1:-}" = uninstall ] || [ ! -d "$STAGE" ] || return 0     # (an install from the drive is due: it needs it)
  drive_install_runs && return 0                                # (it takes the screen away itself when it ends)
  if screen_on; then                                            # (an older screen, which does not end by itself)
    es_code /emukill 10 >/dev/null
    echo "ended the progress screen of an earlier install from the boot drive, which was on the screen"
    for i in $(seq 1 10); do screen_on || break; sleep 1; done
    sleep 2                                                     # (EmulationStation notes it was played, first)
  fi
  if [ -e "$SCREEN" ] || [ -e "$SCREEN_RECOVERY/retropie-web-install.xml" ] \
     || grep -qF "${SCREEN##*/}" "$SCREEN_DIR/gamelist.xml" 2>/dev/null; then
    screen_remove
    # EmulationStation still knows it: as it reads its lists again, it first saves what changed in them (the
    # screen's play count, if someone started it), its entry once more; it no longer knows the screen after that
    if es_up && ! in_game; then
      es_code /reloadgames 60 >/dev/null
      for i in $(seq 1 5); do sleep 2; screen_remove; done
    fi
    echo "removed the progress screen that an earlier install from the boot drive left in Pygame"
  fi
  grep -qF "${SCREEN##*/}" "$SCREEN_DIR/gamelist.xml" 2>/dev/null || rm -f "$SCREEN_LIST_MADE"
  return 0
}

# ---------------------------------------------------------------------------------------------- at the start
boot_stage() {
  [ -f "$CARD/batocera/install.sh" ] || return 0
  mkdir -p "$BASE" "$(dirname "$LOG")"
  rm -rf "$STAGE.new"
  if ! { mkdir -p "$STAGE.new" && cp -R "$CARD/." "$STAGE.new/"; }; then
    echo "$(date '+%F %T') copying the web panel from $CARD failed (is /userdata full?)" >>"$LOG"
    rm -rf "$STAGE.new"
    return 0
  fi
  # Windows line endings, if anything on the PC added them, out of the text files
  find "$STAGE.new" -type f -exec env LC_ALL=C grep -Iq . {} \; -exec sed -i 's/\r$//' {} +
  rm -rf "$STAGE" && mv "$STAGE.new" "$STAGE"
  screen_add 2>>"$LOG"
  # in a session of its own: the start-up goes on (and EmulationStation comes up) while it waits for the network
  setsid -f /bin/bash "$STAGE/batocera/bin/sd-card.sh" install </dev/null >>"$LOG" 2>&1
  return 0
}

# ---------------------------------------------------------------------------------------------- in the background
online() { curl -fsI --max-time 8 https://github.com >/dev/null 2>&1; }
es_code() { curl -s -o /dev/null -m "${2:-3}" -w '%{http_code}' "$ES$1" 2>/dev/null || true; }
es_up() { [ "$(es_code /caps)" = 200 ]; }
in_game() { [ "$(es_code /runningGame)" = 200 ]; }
screen_on() { curl -s -m 3 "$ES/runningGame" 2>/dev/null | grep -qF "$SCREEN"; }
es_say() {          # es_say /notify|/messagebox TEXT
  printf '%s' "$2" | curl -s -o /dev/null -m 10 -H 'Content-Type: text/plain; charset=utf-8' --data-binary @- "$ES$1" || true
}

# what the screen shows: status KEY=VALUE ... sets those and keeps the others (install-screen.py: read_status)
declare -A ST=()
status() {
  local kv k
  for kv in "$@"; do ST[${kv%%=*}]=${kv#*=}; done
  { for k in "${!ST[@]}"; do printf '%s=%s\n' "$k" "${ST[$k]}"; done; } > "$STATUS.new" && mv -f "$STATUS.new" "$STATUS"
}
phase() { status phase="$1" since="$(date +%s)" "${@:2}"; }
status_get() { sed -n "s/^$1=//p" "$STATUS" 2>/dev/null; }

note_text() {       # a notification with the current step, when the screen is not shown
  local now since pct what
  now=$(date +%s); since=$(status_get since)
  case "$(status_get phase)" in
    network)
      what="Web panel: waiting for an internet connection, $(clock $(( $(status_get until) - now ))) more at most"
      if [ "$(status_get try)" -lt "$TRIES" ] 2>/dev/null; then
        echo "$what (then it tries again at the next start). Network settings are in the main menu."
      else
        echo "$what. This is the last try: after that it gives up. Network settings are in the main menu."
      fi ;;
    install)
      IFS=$'\t' read -r pct what < "$RUN/progress" 2>/dev/null || { pct=0; what="Starting the installer"; }
      echo "Web panel: installing, $what ($pct%), $(clock $(( now - since ))). Please leave the arcade on." ;;
    *) echo "Web panel: getting ready to install it ($(clock $(( now - since )))). Please leave the arcade on." ;;
  esac
}
clock() { local s=$(( $1 < 0 ? 0 : $1 )); printf '%d:%02d' $((s / 60)) $((s % 60)); }

result_text() {     # the result, for EmulationStation's message box (when nobody saw it on the screen)
  local tried; tried=$(status_get try)
  if [ "$(status_get phase)" = done ]; then
    printf '%s\n\n%s\n\n%s\n%s' "The web panel (RetroPie-Web) is installed." \
      "Open it in a browser on a phone, tablet or PC in the same network:  $(status_get url)" \
      "$(if [ "$(status_get admin)" = 1 ]; then echo 'Sign in as admin with the password admin; you then choose your own.'; else echo 'Sign in with your account, as before.'; fi)" \
      "$([ "$(status_get menu)" = 0 ] || echo 'Ports > Web Panel shows the address again, with a QR code.')"
  elif [ "$(status_get again)" = 1 ]; then
    printf '%s\n\n%s\n\n%s' "The web panel (RetroPie-Web) could not be installed. $(status_get reason)" \
      "It tries again at the next start (this was try $tried of $TRIES)." \
      "Its log: retropie-web-install.log on the boot drive, and $LOG."
  else
    printf '%s\n\n%s\n\n%s' "The web panel (RetroPie-Web) could not be installed. $(status_get reason)" \
      "It does not try again (it tried $tried times). Put it on the drive from a PC once more, or install it from a PC over the network." \
      "Its log: retropie-web-install.log on the boot drive, and $LOG."
  fi
}

result_seconds() { case "$(status_get phase)" in done) echo 90 ;; *) echo 60 ;; esac; }  # (install-screen.py: RESULT_SECONDS)

launched=0
launch_screen() {   # the screen, through EmulationStation (as a game); 0 once it has shown itself (launched: when)
  local i try
  [ -f "$SCREEN" ] || return 1
  for try in 1 2; do
    rm -f "$RUN/screen"
    launched=$(date +%s)
    printf '%s' "$SCREEN" | curl -s -o /dev/null -m 10 --data-binary @- "$ES/launch"
    for i in $(seq 1 40); do
      case "$(cat "$RUN/screen" 2>/dev/null)" in
        shown*|closed*) return 0 ;;
        failed*) return 1 ;;
      esac
      [ "$i" -gt 15 ] && ! screen_on && break       # EmulationStation did not start it
      sleep 1
    done
    screen_on && return 0                           # (still starting: slow, but there)
    [ "$try" = 2 ] && break
    # EmulationStation read its game lists before the screen was there: read them again, then once more
    in_game && return 1
    echo "--  EmulationStation did not start the progress screen: it reads its game lists again"
    es_code /reloadgames 60 >/dev/null
    sleep 15
  done
  return 1
}

# In the background while the installation runs: the progress on the screen, from the moment EmulationStation runs,
# until its result has been seen (or could not be shown). Writes $RUN/tell when EmulationStation is to show the
# result in a message box once the screen is gone.
keeper() {
  local st mode=screen launches=0 final now ended=0 next_note=0 on=0 drawn=0 stuck seen kills=0 next_kill=0
  [ -f "$SCREEN" ] || mode=notes
  while :; do
    now=$(date +%s)
    final=0; case "$(status_get phase)" in done|failed) final=1 ;; esac
    if [ "$final" = 1 ]; then
      [ "$ended" = 0 ] && ended=$now
      if [ $((now - ended)) -gt "$RESULT_WAIT" ] || { [ $((now - ended)) -gt "$ES_GONE_WAIT" ] && ! es_up; }; then
        echo "--  the result was not shown on the screen (EmulationStation was not running, or a game ran all along)"
        return 0
      fi
    fi
    if screen_on; then
      # a screen that seems stuck holds the display and the controllers: EmulationStation ends it, notifications instead
      [ "$on" -gt 0 ] || on=$now                    # (since when it is on)
      stuck=""
      case "$(cat "$RUN/screen" 2>/dev/null)" in
        shown*|closed*) [ "$drawn" -gt 0 ] || drawn=$now ;;
        *) [ $((now - on)) -lt "$SHOWN_WAIT" ] || stuck="it did not draw within $SHOWN_WAIT seconds" ;;
      esac
      if [ "$final" = 1 ] && [ "$drawn" -gt 0 ]; then
        seen=$(( drawn > ended ? drawn : ended ))   # (since when it shows the result)
        [ $((now - seen)) -le $(( $(result_seconds) + RESULT_LATE )) ] \
          || stuck="it was still on $((now - seen)) seconds after the result"
      fi
      if [ -n "$stuck" ] && [ "$kills" -lt 3 ] && [ "$now" -ge "$next_kill" ]; then
        echo "--  the progress screen seems stuck ($stuck): EmulationStation ends it, and shows notifications instead"
        es_code /emukill 10 >/dev/null
        mode=notes; kills=$((kills + 1)); next_kill=$((now + 20))
      fi
      sleep 2; continue
    fi
    on=0; drawn=0
    st=$(cat "$RUN/screen" 2>/dev/null || true)
    case "$st" in
      "closed "*" done"|"closed "*" failed")       # the result was on the screen
        echo "--  progress screen: ${st% *} (on the result)"
        case "$st" in "closed timeout"*) result_text > "$RUN/tell" ;; esac   # nobody pressed a button
        return 0 ;;
      failed*)
        if [ "$mode" = screen ]; then
          echo "--  the progress screen cannot draw (${st#failed }): EmulationStation's notifications instead"
          mode=notes
        fi ;;
    esac
    if ! es_up || in_game; then sleep 3; continue; fi        # no EmulationStation yet, or someone plays
    # the screen: at first, and for the result (closed before it, with Hotkey + Start, it stays closed until then)
    if [ "$mode" = screen ] && { [ "$final" = 1 ] || [ -z "$st" ]; }; then
      if [ "$launches" -lt 5 ] && launch_screen; then
        launches=$((launches + 1)); on=$launched
        echo "--  progress screen: on ($(status_get phase))"
        continue
      fi
      [ -z "$(cat "$RUN/screen" 2>/dev/null)" ] && echo "--  the progress screen did not start: EmulationStation's notifications instead"
      mode=notes
      continue
    fi
    if [ "$final" = 1 ]; then result_text > "$RUN/tell"; return 0; fi
    if [ "$now" -ge "$next_note" ]; then
      es_say /notify "$(note_text)"
      next_note=$((now + 10))                     # (EmulationStation shows each for 10 seconds)
    fi
    sleep 1
  done
}

unhook() {         # the hook and the release off the drive; the user's own postshare.sh back
  boot_rw || { echo "could not write to $BOOT: remove postshare.sh and retropie-web/ from the drive by hand"; return 1; }
  if [ -f "$CARD/postshare.sh.before" ]; then
    mv -f "$CARD/postshare.sh.before" "$HOOK"
  elif [ -f "$HOOK" ] && grep -qF "$HOOK_MARK" "$HOOK"; then
    rm -f "$HOOK"
  fi
  rm -rf "$CARD"
  [ "${1:-}" = keep-log ] || rm -f "$CARD_LOG"
  boot_ro
}

why_failed() {     # in plain words: the installer's last error message (its "xx" lines say what went wrong)
  local last
  last=$(tail -c +$(( $2 + 1 )) "$LOG" 2>/dev/null | sed -n 's/^xx  //p' | tail -1)
  if [ -n "$last" ]; then echo "$last"; else echo "The installer stopped with an error (exit code $1)."; fi
}

install_stage() {
  local tries rc from ip url options=() keeper_pid reason="" drivelog=0 admin=0 menu=1 i
  tries=$(cat "$TRIES_FILE" 2>/dev/null || echo 0)
  tries=$((tries + 1))
  echo "$tries" > "$TRIES_FILE"
  echo
  echo "==== $(date '+%F %T') installing the web panel from the boot drive (try $tries of $TRIES)"
  from=$(stat -c %s "$LOG" 2>/dev/null || echo 0)
  rm -rf "$RUN" && mkdir -p "$RUN"
  phase start started="$(date +%s)" try="$tries" tries="$TRIES" pid="$$" log="$LOG" from="$from" progress="$RUN/progress"
  keeper & keeper_pid=$!
  # once the start-up is through (its last step starts Batocera's services, which the installer adds the panel to)
  for i in $(seq 1 120); do grep -q 'S99userservices - started' /var/run/boot.log 2>/dev/null && break; sleep 2; done
  if ! online; then
    echo "waiting for the network (up to $((NET_WAIT / 60)) minutes)..."
    phase network until="$(( $(date +%s) + NET_WAIT ))"
    while ! online && [ "$(date +%s)" -lt "$(status_get until)" ]; do sleep 5; done
  fi
  if online; then
    phase install
    [ -f "$STAGE/options" ] && read -r -a options < "$STAGE/options"
    rm -f "$STAGE/options" "$STAGE/postshare.sh.before"
    ARCADE_PANEL_PROGRESS=$RUN/progress bash "$STAGE/batocera/install.sh" --yes "${options[@]+"${options[@]}"}" 2>&1 \
      | sed -u 's/\x1b\[[0-9;]*m//g'
    rc=${PIPESTATUS[0]}
  else
    echo "The arcade has no internet connection, which the installation needs (a network cable, or Wi-Fi: main menu > Network settings)."
    reason="The arcade has no internet connection, which the installation needs."
    rc=1
  fi
  if [ "$rc" = 0 ]; then
    unhook
    rm -rf "$STAGE" "$TRIES_FILE"
    ip=$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1)
    url="http://${ip:-$(hostname).local}/"
    tail -c +$((from + 1)) "$LOG" | grep -q 'Sign in as "admin"' && admin=1
    case " ${options[*]-} " in *" --no-menu "*) menu=0 ;; esac
    echo "==== $(date '+%F %T') done: $url"
    phase done url="$url" admin="$admin" menu="$menu"
  else
    [ -n "$reason" ] || reason=$(why_failed "$rc" "$from")
    boot_rw && { tail -200 "$LOG" > "$CARD_LOG" && drivelog=1; boot_ro; }
    if [ "$tries" -lt "$TRIES" ]; then
      echo "==== $(date '+%F %T') failed (exit code $rc): trying again at the next start"
      phase failed reason="$reason" again=1 drivelog="$drivelog"
    else
      echo "==== $(date '+%F %T') failed (exit code $rc) $tries times: giving up"
      unhook keep-log
      rm -rf "$STAGE" "$TRIES_FILE"
      phase failed reason="$reason" again=0 drivelog="$drivelog"
    fi
  fi
  wait "$keeper_pid"
  # the screen out of the game lists again (and "Web Panel" into Ports, if a game or the screen held that back)
  screen_remove
  if es_up && ! in_game; then
    es_code /reloadgames 60 >/dev/null
    sleep 5                                         # (EmulationStation reads its lists again first)
  fi
  [ -s "$RUN/tell" ] && es_say /messagebox "$(cat "$RUN/tell")"
  # EmulationStation saves what it changed in its lists (play count, time played) as it reads them again: the
  # screen's entry, once more. It no longer knows the screen after that.
  for i in $(seq 1 10); do screen_remove; sleep 3; done
  echo "==== $(date '+%F %T') finished"
}

case "${1:-}" in
  boot)    boot_stage ;;
  install) install_stage ;;
  clean)   clean "${2:-}" ;;
  *)       sed -n '2,/^set -u/p' "$0" | sed '$d; s/^# \{0,1\}//' >&2; exit 2 ;;
esac
exit 0
