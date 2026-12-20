#!/bin/bash
# Batocera shares all of /userdata on the network, by default to anyone and as root. This tells Samba to hide and
# refuse the panel's files on every share (veto files): the panel's folder (its code, accounts, keys and settings),
# its service script and its game hook (both named retropie_web), and its Ports entry. If Samba runs, it reloads its
# configuration at once.
#   samba-hide.sh [hide|unhide]
# Self-contained on purpose: the installer also copies it into /boot/boot-custom.sh, which Batocera runs at the very
# start of the boot, before /userdata is mounted and before Samba starts, so the files are never shared, not even
# for the seconds until the panel's service starts (or when that service is switched off).
VETO="retropie-web/retropie_web/Web Panel.sh/"
changed=0
for f in /etc/samba/smb.conf /etc/samba/smb-secure.conf; do
  [ -f "$f" ] || continue
  if [ "${1:-hide}" = unhide ]; then
    grep -qF "/$VETO" "$f" || continue
    awk -v add="$VETO" '
      /^[ \t]*veto files[ \t]*=/ {
        i = index($0, "/" add)
        if (i) { $0 = substr($0, 1, i) substr($0, i + 1 + length(add)) }
        if ($0 ~ /^[ \t]*veto files[ \t]*=[ \t]*\/?[ \t]*$/) next
      }
      { print }' "$f" > "$f.arcade-new" || { rm -f "$f.arcade-new"; continue; }
  else
    awk -v add="$VETO" '
      function finish() { if (inshare && !done) print "veto files = /" add; done = 0 }
      /^[ \t]*\[/ { finish(); inshare = ($0 !~ /^[ \t]*\[(global|printers|print\$)\]/) }
      inshare && /^[ \t]*veto files[ \t]*=/ {
        if (!done && index($0, "/" add) == 0) { sub(/\/?[ \t]*$/, ""); $0 = $0 "/" add }
        done = 1
      }
      { print }
      END { finish() }' "$f" > "$f.arcade-new" || { rm -f "$f.arcade-new"; continue; }
  fi
  if cmp -s "$f" "$f.arcade-new"; then rm -f "$f.arcade-new"; else chmod 644 "$f.arcade-new"; mv -f "$f.arcade-new" "$f"; changed=1; fi
done
[ "$changed" = 1 ] && pidof smbd >/dev/null 2>&1 && kill -HUP $(pidof smbd) 2>/dev/null
exit 0
