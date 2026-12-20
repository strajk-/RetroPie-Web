#!/bin/bash
# A Batocera Raspberry Pi 3 (bcm2837, aarch64) test VM under QEMU, for trying the installer and the backend on ARM
# without Pi hardware. QEMU emulates no Pi GPU, so EmulationStation never starts: the userland, network and SSH do.
#
#   pi-vm.sh create <batocera-bcm2837-*.img.gz>   unpack the image as a read-only base, take its kernel, initrd and
#                                                 device tree out of it and make the VM's disk on it
#   pi-vm.sh key <public key file>                let that key log in as root (VM must be off; first run the VM once)
#   pi-vm.sh run [extra qemu options]             start it: no window, SSH on localhost:2223, the panel on :8071
#   pi-vm.sh fwd [GUEST-ADDRESS]                  point SSH (2223) and the panel (8071) at the guest's address
#                                                 again: after a reboot inside the VM, Batocera can come back as
#                                                 10.0.2.16 instead of 10.0.2.15 (the default here: 10.0.2.16)
#   pi-vm.sh off [--hard]                         a clean shutdown, typed on its serial console (the emulated Pi has
#                                                 no power button); --hard ends QEMU at once, like pulling the plug
#   pi-vm.sh reset                                throw the disk away and start again from the image
#
# QEMU's raspi3b machine: 4 Cortex-A53 cores (emulated, no KVM), 1 GB, the Pi's SD card controller and its USB host
# with a USB network adapter and a keyboard on it (for the monitor's sendkey, e.g. ctrl-alt-delete reboots cleanly).
# No sound card: PipeWire runs with its dummy output. The Pi's firmware does not run: QEMU loads the kernel, initrd
# and device tree the firmware would have loaded, with the image's cmdline.txt plus what the firmware adds
# (boot/cmdline here).
# The SD card size must be a power of two, so the disk is rounded up. On its first start Batocera grows SHARE to fill
# the card and formats it, and QEMU's SD card erases at about 10 MB/s (16 minutes for this); `create` does that step
# once, the same way (the image's own mke2fs.conf), in a read-only layer: base.raw <- first.qcow2 <- disk.qcow2.
# Batocera's first start still runs (it then skips the format) and fills /userdata. `reset` remakes disk.qcow2 only.
# The serial console (the mini UART, ttyS0; Batocera logs root in on it) is the unix socket
# /tmp/batocera-pi3-con.sock, logged to serial.log; talk to it with: socat -,raw,echo=0 UNIX-CONNECT:<that socket>
# Needs: qemu-system-arm (qemu-system-aarch64), qemu-utils, squashfs-tools, device-tree-compiler, and the nbd module.
set -euo pipefail
DIR=${BATOCERA_VM_DIR:-$HOME/batocera-vm/pi3}
MON=/tmp/batocera-pi3-mon.sock
CON=/tmp/batocera-pi3-con.sock
SSH_PORT=2223
HTTP_PORT=8071
DTB=bcm2710-rpi-3-b.dtb   # the board QEMU emulates
mkdir -p "$DIR"
cd "$DIR"

running() { pgrep -f "file=$DIR/disk.qcow2" >/dev/null; }

monitor() {   # monitor <command>
  python3 -c "
import socket, sys, time
s = socket.socket(socket.AF_UNIX); s.connect('$MON'); time.sleep(0.3); s.recv(65536)
s.send(sys.argv[1].encode() + b'\n'); time.sleep(0.3)" "$1"
}

nbd_connect() {   # nbd_connect <qcow2>: sets $nbd, disconnects on exit
  sudo modprobe nbd max_part=8
  nbd=
  for d in /sys/block/nbd*; do
    [ "$(cat "$d/size")" = 0 ] && { nbd=/dev/${d##*/}; break; }
  done
  [ -n "$nbd" ] || { echo "no free nbd device"; exit 1; }
  sudo qemu-nbd --connect="$nbd" "$1"
  trap 'sudo umount /mnt/batocera-pi3-share 2>/dev/null || true; sudo qemu-nbd --disconnect "$nbd" >/dev/null' EXIT
  for _ in $(seq 20); do [ -b "${nbd}p2" ] && break; sleep 0.5; done
}

make_disk() {
  rm -f disk.qcow2
  qemu-img create -q -f qcow2 -b first.qcow2 -F qcow2 disk.qcow2
  echo "made $DIR/disk.qcow2 on $DIR/first.qcow2 and $DIR/base.raw"
}

case "${1:-}" in
  create)
    [ -n "${2:-}" ] || { echo "usage: $0 create <batocera-bcm2837-*.img.gz>"; exit 1; }
    [ -f base.raw ] && { echo "$DIR/base.raw exists: use reset, or delete it first"; exit 1; }
    gunzip -c "$2" > base.raw.part
    mv base.raw.part base.raw
    chmod a-w base.raw
    # The boot partition (FAT, label BATOCERA): the kernel and initrd are in boot/, the device trees at the top,
    # the system in the squashfs boot/batocera.
    loop=$(sudo losetup --read-only --find --show --partscan base.raw)
    trap 'sudo umount /mnt/batocera-pi3-boot 2>/dev/null || true; sudo losetup -d "$loop"' EXIT
    for _ in $(seq 20); do [ -b "${loop}p1" ] && break; sleep 0.5; done
    sudo mkdir -p /mnt/batocera-pi3-boot
    sudo mount -o ro "${loop}p1" /mnt/batocera-pi3-boot
    rm -rf boot
    mkdir -p boot
    cp /mnt/batocera-pi3-boot/boot/linux /mnt/batocera-pi3-boot/boot/initrd.lz4 "/mnt/batocera-pi3-boot/$DTB" \
      /mnt/batocera-pi3-boot/cmdline.txt boot/
    unsquashfs -q -n -d boot/sys /mnt/batocera-pi3-boot/boot/batocera etc/mke2fs.conf >/dev/null
    mv boot/sys/etc/mke2fs.conf boot/
    rm -rf boot/sys
    chmod u+w boot/*
    sudo umount /mnt/batocera-pi3-boot
    sudo losetup -d "$loop"
    trap - EXIT
    # What the firmware puts before cmdline.txt (the device tree's own bootargs), then cmdline.txt with the console
    # on the serial port, then what the emulated hardware needs: the Pi's USB driver hangs on QEMU's USB host unless
    # its FIQ handling is off.
    {
      fdtget "boot/$DTB" /chosen bootargs 2>/dev/null || echo "coherent_pool=1M 8250.nr_uarts=1 cgroup_disable=memory"
      tr -s ' \n' '\n\n' < boot/cmdline.txt | grep -v '^console=' | grep -v '^$' || true
      echo "console=ttyS0,115200 dwc_otg.fiq_fsm_enable=0 dwc_otg.fiq_enable=0 dwc_otg.lpm_enable=0"
    } | tr '\n' ' ' | sed 's/ *$//' > boot/cmdline
    echo >> boot/cmdline
    echo "kernel command line: $(cat boot/cmdline)"
    # first.qcow2: the card, its size rounded up to a power of two, with SHARE grown to the end and formatted, as
    # Batocera's first start would (S02resize: parted resizepart 100%, mkfs.ext4 -L SHARE).
    size=$((16 << 30))
    while [ "$size" -lt "$(stat -c %s base.raw)" ]; do size=$((size * 2)); done
    rm -f first.qcow2
    qemu-img create -q -f qcow2 -b base.raw -F raw first.qcow2 "$size"
    nbd_connect first.qcow2
    echo ',+' | sudo sfdisk -q -N 2 "$nbd"
    sudo partx -u "$nbd" 2>/dev/null || true
    sleep 1
    sudo env MKE2FS_CONFIG="$DIR/boot/mke2fs.conf" mkfs.ext4 -L SHARE -q -F -F "${nbd}p2"
    sudo qemu-nbd --disconnect "$nbd" >/dev/null
    trap - EXIT
    chmod a-w first.qcow2
    echo "made $DIR/first.qcow2 ($((size >> 30)) GB, SHARE formatted)"
    make_disk
    echo "Run it once, let Batocera finish its first start (SSH answers on port $SSH_PORT), then use off and key."
    ;;
  reset)
    running && { echo "the VM is running: run $0 off first"; exit 1; }
    make_disk
    echo "disk reset to the image"
    ;;
  key)
    [ -f "${2:-}" ] || { echo "usage: $0 key <public key file>"; exit 1; }
    running && { echo "the VM is running: run $0 off first"; exit 1; }
    nbd_connect disk.qcow2
    sudo mkdir -p /mnt/batocera-pi3-share
    sudo mount "${nbd}p2" /mnt/batocera-pi3-share      # SHARE, mounted as /userdata in the guest
    [ -d /mnt/batocera-pi3-share/system ] \
      || { echo "/userdata is empty: run the VM once and let it finish its first start"; exit 1; }
    sudo mkdir -p /mnt/batocera-pi3-share/system/.ssh   # root's ~/.ssh is /userdata/system/.ssh
    sudo tee -a /mnt/batocera-pi3-share/system/.ssh/authorized_keys < "$2" >/dev/null
    sudo chmod 700 /mnt/batocera-pi3-share/system/.ssh
    sudo chmod 600 /mnt/batocera-pi3-share/system/.ssh/authorized_keys
    echo "key added: ssh -i <its private key> -p $SSH_PORT root@127.0.0.1"
    ;;
  fwd)
    running || { echo "the VM is not running"; exit 1; }
    guest=${2:-10.0.2.16}
    for c in "hostfwd_remove tcp::$SSH_PORT" "hostfwd_add tcp::$SSH_PORT-$guest:22" \
             "hostfwd_remove tcp::$HTTP_PORT" "hostfwd_add tcp::$HTTP_PORT-$guest:80"; do
      monitor "$c"
    done
    echo "SSH on localhost:$SSH_PORT and the panel on :$HTTP_PORT now lead to $guest"
    ;;
  off)
    running || { echo "the VM is not running"; exit 0; }
    if [ "${2:-}" = --hard ]; then
      monitor quit
      echo "QEMU stopped"
      exit 0
    fi
    # Batocera's serial console is a root shell: type poweroff on it. Its shutdown ends in the Pi's power-off
    # (the watchdog), which ends QEMU; if it does not, QEMU is stopped once the kernel says it powered down.
    python3 -c "
import socket, time
s = socket.socket(socket.AF_UNIX); s.connect('$CON')
s.send(b'\x03\n'); time.sleep(1); s.send(b'poweroff\n'); time.sleep(1)"
    echo "poweroff typed on the console, waiting for the shutdown"
    for _ in $(seq 300); do
      running || { echo "the VM is off"; exit 0; }
      if grep -qa 'reboot: Power down' serial.log; then
        sleep 2
        running && { monitor quit; echo "the guest powered down; QEMU stopped"; exit 0; }
        echo "the VM is off"
        exit 0
      fi
      sleep 1
    done
    echo "still running after 5 minutes: $0 off --hard ends it"
    exit 1
    ;;
  run)
    shift
    [ -f disk.qcow2 ] || { echo "no disk: run $0 create first"; exit 1; }
    running && { echo "the VM is already running"; exit 1; }
    exec qemu-system-aarch64 -name "Batocera (Pi 3 test VM)" -M raspi3b -m 1G \
      -kernel boot/linux -initrd boot/initrd.lz4 -dtb "boot/$DTB" -append "$(cat boot/cmdline)" \
      -drive "file=$DIR/disk.qcow2,if=sd,format=qcow2,cache=writeback" \
      -netdev "user,id=n0,hostfwd=tcp::$SSH_PORT-:22,hostfwd=tcp::$HTTP_PORT-:80" -device usb-net,netdev=n0 \
      -device usb-kbd -display none -monitor "unix:$MON,server,nowait" \
      -chardev "socket,id=con,path=$CON,server=on,wait=off,logfile=$DIR/serial.log" -serial null -serial chardev:con \
      "$@"
    ;;
  *)
    sed -n '2,14p' "$0"
    exit 1
    ;;
esac
