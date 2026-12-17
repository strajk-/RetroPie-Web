#!/bin/bash
# Runs ON THE PI, started by tools/deploy.ps1 from an unpacked upload:
#   ./list.txt   one path per line, relative to / (for example opt/arcade-panel/control.py)
#   ./files/...  the new contents
# Installs each file keeping the owner and mode of the file it replaces, then restarts what needs it.
# FORCE=1 restarts arcade-control even while a browser is connected to the panel.
set -u
cd "$(dirname "$0")" || exit 1

restart=()
reload=0
control=0
caddy=0
notes=()

while IFS= read -r rel; do
  [ -n "$rel" ] || continue
  case "$rel" in
    /*|*..*|home/pi/RetroPie*) echo "refusing $rel"; continue ;;   # never outside /, never the ROM SSD
  esac
  src="files/$rel"
  dst="/$rel"
  if [ -e "$dst" ]; then
    mode=$(stat -c %a "$dst"); own=$(stat -c %U "$dst"); grp=$(stat -c %G "$dst")
  else
    case "$rel" in
      home/pi/*)                           mode=644; own=pi;   grp=pi ;;
      usr/local/bin/*|usr/local/sbin/*|*.py|*.sh|opt/arcade-panel/menu/arcade-panel-menu) mode=755; own=root; grp=root ;;
      *)                                   mode=644; own=root; grp=root ;;
    esac
    if [ "$own" = pi ]; then mkdir -p "$(dirname "$dst")"; else sudo mkdir -p "$(dirname "$dst")"; fi
  fi
  if [ "$rel" = etc/caddy/Caddyfile ] && ! err=$(sudo caddy validate --adapter caddyfile --config "$src" 2>&1); then
    echo "NOT installing $dst: it does not validate"; printf '%s\n' "$err" | tail -3; continue
  fi
  if ! sudo install -m "$mode" -o "$own" -g "$grp" "$src" "$dst"; then
    echo "FAILED to install $dst"; continue
  fi
  echo "installed $dst ($mode $own:$grp)"

  case "$rel" in
    opt/arcade-panel/control.py|opt/arcade-panel/accounts.py|opt/arcade-panel/update.py|opt/arcade-panel/library.py) control=1 ;;
    opt/arcade-panel/menu/*)            ;;                                # used when the menu entry starts
    etc/systemd/system/arcade-control.service) reload=1; control=1 ;;   # same "is someone using it?" check
    opt/arcade-panel/www/*)             notes+=("the page is served straight from disk: reload it in the browser (Ctrl+F5)") ;;
    etc/systemd/system/arcade-capture.service) reload=1; notes+=("arcade-capture.service is used from the next stream start") ;;
    etc/systemd/system/arcade-panel-recover.service) reload=1; enable=1 ;;   # runs at start-up only, when needed
    etc/systemd/system/*.service)       reload=1; restart+=("$(basename "$rel")") ;;
    etc/mediamtx/mediamtx.yml)          restart+=(mediamtx.service) ;;
    usr/local/sbin/arcade-firewall.sh)  restart+=(arcade-firewall.service) ;;
    usr/local/bin/wifi-keepalive.sh)    restart+=(wifi-keepalive.service) ;;
    usr/local/bin/arcade-capture*.sh)   notes+=("$(basename "$rel") is used from the next stream start") ;;
    home/pi/.config/wireplumber/*)      notes+=("wireplumber settings apply after a reboot") ;;
    etc/default/arcade-panel.example)   ;;                                # documentation only
    etc/caddy/Caddyfile)                caddy=1 ;;
  esac
done < list.txt

if [ "$reload" = 1 ]; then sudo systemctl daemon-reload && echo "systemd reloaded"; fi
if [ "${enable:-0}" = 1 ]; then sudo systemctl enable -q arcade-panel-recover && echo "enabled arcade-panel-recover (start-up only)"; fi

if [ "$control" = 1 ]; then
  status=$(curl -s --max-time 3 http://127.0.0.1:8890/status)
  if [ "${FORCE:-0}" != 1 ] && [ -n "$status" ] && ! printf '%s' "$status" | grep -q '"clients": 0'; then
    echo "NOT restarting arcade-control: a browser is connected to the panel ($status)."
    echo "  Someone may be playing with the web pad. Deploy again later, or with -Force."
    if [ "$caddy" = 1 ]; then
      caddy=0; echo "NOT restarting caddy either: its login check needs the new arcade-control."
    fi
  else
    restart+=(arcade-control.service)
  fi
fi

# restart each unit once
for u in $(printf '%s\n' "${restart[@]+"${restart[@]}"}" | sort -u); do
  sudo systemctl restart "$u"
  echo "restarted $u: $(systemctl is-active "$u")"
done

# Caddy last, so the login check it asks control.py for is already there
if [ "$caddy" = 1 ]; then
  sudo systemctl restart caddy
  echo "restarted caddy.service: $(systemctl is-active caddy)"
fi

printf '%s\n' "${notes[@]+"${notes[@]}"}" | sort -u | sed '/^$/d; s/^/note: /'
