#!/bin/bash
# A Batocera PC (x86_64) test VM under QEMU/KVM, for trying the panel on Batocera without Batocera hardware.
# Runs on Linux with KVM, including WSL2 on Windows 11 (WSLg shows the VM's screen as a normal window).
#
#   pc-vm.sh create <batocera-x86_64-*.img.gz>   unpack the image as a read-only base and make the VM's disk on it
#   pc-vm.sh key <public key file>                let that key log in as root (VM must be off; first run the VM once)
#   pc-vm.sh run [extra qemu options]             start it: a window, SSH on localhost:2222, the panel on :8070,
#                                                 the stream's WebRTC media on 8189 (TCP and UDP)
#   pc-vm.sh off                                  press its power button (a clean shutdown)
#   pc-vm.sh reset                                throw the disk away and start again from the base
#   pc-vm.sh clone <n>                            (main VM off) a second VM number n: a copy of the main VM's disk
#                                                 on the same base, in ~/batocera-vm/pc<n>. Run it with
#                                                 BATOCERA_VM_TAG=<n> pc-vm.sh run: SSH on 2230+n, the panel on
#                                                 8080+n, WebRTC on 8190+n, 2.5 GB of memory (BATOCERA_VM_MEM)
#
# Low latency (WebRTC) from a browser outside the VM: MediaMTX offers the guest's own address (10.0.2.15), which
# nothing outside reaches, so tell it the addresses that lead to the forwarded port 8189, in the guest's
# /userdata/system/retropie-web/state/settings:
#   MTX_WEBRTCADDITIONALHOSTS=127.0.0.1                   a browser on the same machine (TCP; and UDP on Linux)
#   MTX_WEBRTCADDITIONALHOSTS=127.0.0.1,<WSL's address>   WSL2: its localhost relay to Windows carries TCP only;
#                                                         UDP reaches the VM by WSL's own address (hostname -I)
# then `batocera-services restart retropie_web` in the guest (MediaMTX reads it at its start).
#
# The disk is a qcow2 layer over the unpacked image, so `reset` takes seconds. The sound card is real to the guest
# but plays nowhere (-audiodev none): the stream's audio path works and the PC stays silent. Batocera 44 has no
# software OpenGL, so the screen needs virtio-vga-gl (virgl); WSLg renders it. Needs: qemu-system-x86, qemu-utils,
# qemu-system-modules-opengl, and for `key` the nbd kernel module.
set -euo pipefail
TAG=${BATOCERA_VM_TAG:-}                  # empty: the main VM; a number: a clone of it (see clone)
DIR=${BATOCERA_VM_DIR:-$HOME/batocera-vm/pc$TAG}
MON=/tmp/batocera-pc$TAG-mon.sock
if [ -n "$TAG" ]; then
  SSH_PORT=$((2230 + TAG)) HTTP_PORT=$((8080 + TAG)) RTC_PORT=$((8190 + TAG)) MEM=${BATOCERA_VM_MEM:-2560}
else
  SSH_PORT=2222 HTTP_PORT=8070 RTC_PORT=8189 MEM=${BATOCERA_VM_MEM:-4096}
fi
mkdir -p "$DIR"
cd "$DIR"

case "${1:-}" in
  create)
    [ -n "${2:-}" ] || { echo "usage: $0 create <batocera-x86_64-*.img.gz>"; exit 1; }
    [ -f base.raw ] && { echo "$DIR/base.raw exists: use reset, or delete it first"; exit 1; }
    gunzip -c "$2" > base.raw
    chmod a-w base.raw
    qemu-img create -q -f qcow2 -b base.raw -F raw disk.qcow2 40G
    echo "made $DIR/disk.qcow2 (40 GB) on $DIR/base.raw. Run it once, let Batocera finish its first start, then use off and key."
    ;;
  clone)
    [[ "${2:-}" =~ ^[0-9]+$ ]] || { echo "usage: $0 clone <number>"; exit 1; }
    pgrep -f "file=$DIR/disk.qcow2" >/dev/null && { echo "the main VM is running: run $0 off first"; exit 1; }
    base=$(qemu-img info disk.qcow2 | sed -n 's/^backing file: \([^ ]*\).*/\1/p')
    mkdir -p "$DIR$2"
    ln -sfn "$DIR/$base" "$DIR$2/$base"
    cp --sparse=always disk.qcow2 "$DIR$2/disk.qcow2"
    echo "made $DIR$2: run it with BATOCERA_VM_TAG=$2 $0 run (SSH on $((2230 + $2)), the panel on $((8080 + $2)))"
    ;;
  reset)
    rm -f disk.qcow2
    qemu-img create -q -f qcow2 -b base.raw -F raw disk.qcow2 40G
    echo "disk reset to the image"
    ;;
  key)
    [ -f "${2:-}" ] || { echo "usage: $0 key <public key file>"; exit 1; }
    pgrep -f "file=$DIR/disk.qcow2" >/dev/null && { echo "the VM is running: run $0 off first"; exit 1; }
    sudo modprobe nbd max_part=8
    sudo qemu-nbd --connect=/dev/nbd0 disk.qcow2
    trap 'sudo umount /mnt/batocera-share 2>/dev/null || true; sudo qemu-nbd --disconnect /dev/nbd0 >/dev/null' EXIT
    sleep 1
    sudo mkdir -p /mnt/batocera-share
    sudo mount /dev/nbd0p2 /mnt/batocera-share      # SHARE, mounted as /userdata in the guest
    sudo mkdir -p /mnt/batocera-share/system/.ssh   # root's ~/.ssh is /userdata/system/.ssh
    sudo tee -a /mnt/batocera-share/system/.ssh/authorized_keys < "$2" >/dev/null
    sudo chmod 700 /mnt/batocera-share/system/.ssh
    sudo chmod 600 /mnt/batocera-share/system/.ssh/authorized_keys
    echo "key added: ssh -i <its private key> -p 2222 root@127.0.0.1"
    ;;
  off)
    python3 -c "
import socket, time
s = socket.socket(socket.AF_UNIX); s.connect('$MON'); time.sleep(0.3); s.recv(65536)
s.send(b'system_powerdown\n'); time.sleep(0.3)"
    echo "power button pressed"
    ;;
  run)
    shift
    exec qemu-system-x86_64 -name "Batocera (PC test VM${TAG:+ $TAG})" -enable-kvm -cpu host -smp 4 -m "$MEM" -machine q35 \
      -device virtio-vga-gl -display gtk,gl=on,zoom-to-fit=on \
      -device ich9-intel-hda -device hda-duplex,audiodev=snd0 -audiodev none,id=snd0 \
      -netdev user,id=n0,hostfwd=tcp::$SSH_PORT-:22,hostfwd=tcp::$HTTP_PORT-:80,hostfwd=tcp::$RTC_PORT-:8189,hostfwd=udp::$RTC_PORT-:8189 \
      -device virtio-net-pci,netdev=n0 \
      -drive "file=$DIR/disk.qcow2,if=virtio,format=qcow2,cache=writeback" \
      -device qemu-xhci -device usb-tablet \
      -monitor "unix:$MON,server,nowait" -serial "file:$DIR/serial.log" "$@"
    ;;
  *)
    sed -n '2,27p' "$0"
    exit 1
    ;;
esac
