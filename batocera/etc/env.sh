# The web panel's environment on Batocera, for everything of it: the service, the installer, the passwd tool and
# the Ports entry. Sourced by bash (". env.sh"); the panel's folder (ARCADE_BASE) is the one above this file's.
# Batocera starts services with a bare environment, so everything the panel needs is set here.
ARCADE_BASE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export ARCADE_BASE
export ARCADE_PLATFORM=batocera
export ARCADE_APP_DIR=$ARCADE_BASE/app
# the panel's data (state/, readable by root only): what /var/lib/arcade-panel and /etc/arcade-panel hold on RetroPie
export STATE_DIRECTORY=$ARCADE_BASE/state
export ARCADE_LOGIN_FILE=$ARCADE_BASE/state/login
export ARCADE_DEVICES_FILE=$ARCADE_BASE/state/devices
export ARCADE_SETTINGS_FILE=$ARCADE_BASE/state/settings
export ARCADE_USER=root                            # EmulationStation, the emulators and PipeWire all run as root
case ":${PYTHONPATH:-}:" in                         # bcrypt
  *":$ARCADE_BASE/lib:"*) ;;
  *) export PYTHONPATH=$ARCADE_BASE/lib${PYTHONPATH:+:$PYTHONPATH} ;;
esac
export PYTHONUTF8=1
export HOME=/userdata/system
export XDG_RUNTIME_DIR=/var/run                    # PipeWire's and PulseAudio's sockets
export DBUS_SESSION_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:$ARCADE_BASE/bin
[ -f /etc/ssl/certs/ca-certificates.crt ] && export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
# machine settings (see etc/settings.example), all optional
if [ -f "$ARCADE_SETTINGS_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ARCADE_SETTINGS_FILE"
  set +a
fi
