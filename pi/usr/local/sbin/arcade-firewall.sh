#!/bin/bash
# RetroArch's command port (55355) and Network RetroPad ports (55400-55415) accept unauthenticated UDP.
# Only the web panel on this Pi may use them (it sits behind the panel login), so drop them from the network.
RULE="-p udp -m multiport --dports 55355,55400:55415 ! -i lo -j DROP"
for ipt in /usr/sbin/iptables /usr/sbin/ip6tables; do
  [ -x "$ipt" ] || continue
  while $ipt -D INPUT $RULE 2>/dev/null; do :; done
  [ "$1" = "stop" ] || $ipt -I INPUT $RULE
done
