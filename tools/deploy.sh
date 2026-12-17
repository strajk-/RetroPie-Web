#!/bin/bash
# Copies changed files from pi/ to the arcade Pi and restarts what needs it. For Linux and macOS; on Windows
# use deploy.ps1, which does the same.
#
#   tools/deploy.sh --dry-run          list what differs from the Pi, change nothing
#   tools/deploy.sh                    send every file that differs
#   tools/deploy.sh opt/arcade-panel/www/index.html   send only this file, if it differs
#   options: -n / --dry-run, -f / --force (restart arcade-control even while a browser is connected),
#            --config FILE (connection settings; default local/config.psd1)
#
# Each file under pi/ goes to the same path on the Pi (pi/opt/arcade-panel/control.py ->
# /opt/arcade-panel/control.py), with Unix line endings. A replaced file keeps its owner and mode.
# The Pi's address, SSH user and key come from local/config.psd1 (copy tools/config.example.psd1; the same file
# deploy.ps1 reads). For a first install on a new machine use install.sh on the machine itself.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
PIDIR="$ROOT/pi"
CONFIG="$ROOT/local/config.psd1"
DRY=0; FORCE=0; PATHS=()
while [ $# -gt 0 ]; do
  case "$1" in
    -n|--dry-run) DRY=1 ;;
    -f|--force)   FORCE=1 ;;
    --config)     CONFIG=$2; shift ;;
    -h|--help)    sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*)           echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
    *)            PATHS+=("$1") ;;
  esac
  shift
done

[ -f "$CONFIG" ] || { echo "No connection settings in $CONFIG. Copy tools/config.example.psd1 to local/config.psd1 and fill in your Pi's address." >&2; exit 1; }
setting() { sed -nE "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*['\"]([^'\"]*)['\"].*/\1/p" "$CONFIG" | head -1; }
HOST=$(setting Host); SSH_USER=$(setting User); KEY=$(setting SshKey)
KEY=${KEY/#\~/$HOME}
for v in HOST SSH_USER KEY; do [ -n "${!v}" ] || { echo "$CONFIG has no ${v/SSH_USER/User} setting." >&2; exit 1; }; done
[ -f "$KEY" ] || { echo "SSH key not found: $KEY (SshKey in $CONFIG)." >&2; exit 1; }
SSH_OPT=(-i "$KEY" -o BatchMode=yes -o ConnectTimeout=10)
TARGET="$SSH_USER@$HOST"

sha256() { if command -v sha256sum >/dev/null; then sha256sum | cut -d' ' -f1; else shasum -a 256 | cut -d' ' -f1; fi; }

# which files
if [ ${#PATHS[@]} -gt 0 ]; then
  FILES=()
  for p in "${PATHS[@]}"; do
    rel=$(printf '%s' "$p" | sed -E 's#\\#/#g; s#^(\./)?(pi/)?/*##')
    [ -f "$PIDIR/$rel" ] || { echo "No such file under pi/: $rel" >&2; exit 1; }
    FILES+=("$rel")
  done
else
  mapfile -t FILES < <(cd "$PIDIR" && find . -type f ! -path '*/__pycache__/*' ! -name '*.pyc' | sed 's#^\./##' | sort)
fi
for rel in "${FILES[@]}"; do
  [[ "$rel" =~ ^[A-Za-z0-9._/-]+$ ]] || { echo "Unsupported characters in file name: $rel" >&2; exit 1; }
done

# compare with the Pi
# through sudo where it works without a password (as installing does), so root-only files such as the
# Caddyfile compare too; otherwise as the ssh user
REMOTE=$(ssh "${SSH_OPT[@]}" "$TARGET" "cd / && if sudo -n true 2>/dev/null; then s='sudo -n'; else s=; fi; \$s sha256sum ${FILES[*]} 2>/dev/null; true") \
  || { echo "Cannot reach $TARGET over ssh." >&2; exit 1; }
lf() {   # the file as it goes to the Pi: text without Windows line endings, images as they are
  case "$1" in *.png) cat "$PIDIR/$1" ;; *) tr -d '\r' < "$PIDIR/$1" ;; esac
}
CHANGED=()
for rel in "${FILES[@]}"; do
  mine=$(lf "$rel" | sha256)
  theirs=$(printf '%s\n' "$REMOTE" | awk -v f="$rel" '$2 == f { print $1; exit }')
  if [ -z "$theirs" ]; then state=new; elif [ "$theirs" != "$mine" ]; then state=changed; else continue; fi
  printf '%-8s /%s\n' "$state" "$rel"
  CHANGED+=("$rel")
done
[ ${#CHANGED[@]} -gt 0 ] || { echo "Nothing to deploy: the Pi already has these files."; exit 0; }
[ "$DRY" = 1 ] && { echo "(dry run: nothing was sent)"; exit 0; }

# upload as one tar file and install on the Pi (tools/apply-on-pi.sh, shared with deploy.ps1)
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE" "$STAGE.tar"' EXIT
for rel in "${CHANGED[@]}"; do
  mkdir -p "$STAGE/files/$(dirname "$rel")"
  lf "$rel" > "$STAGE/files/$rel"
done
printf '%s\n' "${CHANGED[@]}" > "$STAGE/list.txt"
tr -d '\r' < "$ROOT/tools/apply-on-pi.sh" > "$STAGE/apply-on-pi.sh"
tar -cf "$STAGE.tar" -C "$STAGE" .
scp "${SSH_OPT[@]}" -q "$STAGE.tar" "$TARGET:/tmp/retropie-web-deploy.tar" || { echo "Upload failed." >&2; exit 1; }
ssh "${SSH_OPT[@]}" "$TARGET" "d=/tmp/retropie-web-deploy; rm -rf \$d && mkdir \$d && \
  tar --warning=no-unknown-keyword -xf \$d.tar -C \$d && FORCE=$FORCE bash \$d/apply-on-pi.sh; \
  rc=\$?; rm -rf \$d \$d.tar; exit \$rc" || { echo "Installing on the Pi failed." >&2; exit 1; }
