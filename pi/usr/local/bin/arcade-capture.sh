#!/bin/bash
# MediaMTX on-demand hook (runs as pi): start the root capture service, stop it when told to exit.
sudo -n systemctl start arcade-capture.service
trap "sudo -n systemctl stop arcade-capture.service; exit 0" TERM INT HUP
while true; do sleep 1 & wait $!; done
