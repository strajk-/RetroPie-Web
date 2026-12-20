#!/bin/bash
# Runs a command signed in to the panel of a Batocera test VM (pc-vm.sh, pi-vm.sh): a temporary admin account made
# in the VM (its random password made there and never shown), its session token in ARCADE_SESSION for the
# command, and the account removed again when the command ends, whatever happens.
#
#   vm_session.sh [--port SSH-PORT] [--key KEY] [--] COMMAND ...
#     e.g. vm_session.sh -- node stream_check.mjs http://127.0.0.1:8070 out
#
# SSH port 2222 (the PC VM) and key ~/.ssh/batocera_vm unless given. The account's name starts with "vmtest-".
set -u
PORT=2222
KEY=$HOME/.ssh/batocera_vm
while [ $# -gt 0 ]; do
  case $1 in
    --port) PORT=$2; shift 2 ;;
    --key)  KEY=$2; shift 2 ;;
    --)     shift; break ;;
    *)      break ;;
  esac
done
[ $# -gt 0 ] || { sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
# one attempt with a long timeout: the VM's dropbear turns away quick retries
SSH=(ssh -i "$KEY" -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR
     -o ConnectTimeout=60 -p "$PORT" root@127.0.0.1)
NAME=vmtest-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')

cleanup() {
  "${SSH[@]}" ". /userdata/system/retropie-web/etc/env.sh; sed -i '/^$NAME /d' \"\$ARCADE_LOGIN_FILE\";
               echo \"temporary accounts left: \$(grep -c '^vmtest-' \"\$ARCADE_LOGIN_FILE\")\"" </dev/null >&2
}
trap cleanup EXIT

# made and signed in inside the VM; only the session token comes back
ARCADE_SESSION=$("${SSH[@]}" "NAME=$NAME bash -s" <<'EOF'
set -e
. /userdata/system/retropie-web/etc/env.sh
PW=$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')
HASH=$(cd "$ARCADE_APP_DIR" && python3 -c 'import sys, accounts; print(accounts.hash_password(sys.argv[1]))' "$PW")
echo "$NAME $HASH admin" >> "$ARCADE_LOGIN_FILE"
sleep 1                                   # control.py reads the file again when it changes
J=$(mktemp); trap 'rm -f "$J"' EXIT
python3 -c 'import json, sys; print(json.dumps({"user": sys.argv[1], "password": sys.argv[2]}))' "$NAME" "$PW" |
  curl -s -c "$J" -o /dev/null -w 'sign-in: HTTP %{http_code}\n' -H 'Content-Type: application/json' \
       -H 'Origin: http://127.0.0.1' --data-binary @- http://127.0.0.1/auth/login >&2
awk '$6 == "arcade_session" {print $7}' "$J"
EOF
) || true
[ -n "$ARCADE_SESSION" ] || { echo "no session" >&2; exit 1; }
export ARCADE_SESSION ARCADE_ACCOUNT=$NAME
"$@"
