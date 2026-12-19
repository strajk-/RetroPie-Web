"""RetroPie-Web arcades on the network, made visible to the Android emulator, which sits behind its own network
address translation and never hears multicast DNS from the network.

Every few seconds this asks the network (from this PC) for _retropie-web._tcp, the way the app does, and replays
each arcade's answer inside the emulator, sent to the multicast DNS address there (adb push, then toybox nc).
Android's discovery service takes it as if it had come from the network; the arcade's address in it (on the home
network) is reachable from the emulator, so the app finds and opens the arcade as on a real TV.

usage: python mdns_to_android.py [--serial emulator-5554] [--local 192.168.1.10] [--every 5]
  --local   this PC's address on the home network: picks the network adapter on PCs with several
Stop with Ctrl+C. Windows or Linux; needs adb (ANDROID_HOME).
"""
import argparse
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time

GROUP, PORT = "224.0.0.251", 5353
SERVICE = "_retropie-web._tcp.local"
REMOTE = "/data/local/tmp/retropie-web-mdns.bin"


def adb_path():
    home = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or ""
    for exe in (os.path.join(home, "platform-tools", "adb.exe"), os.path.join(home, "platform-tools", "adb")):
        if os.path.isfile(exe):
            return exe
    return shutil.which("adb") or sys.exit("adb not found (set ANDROID_HOME)")


def query_packet():
    name = b"".join(bytes([len(p)]) + p.encode() for p in SERVICE.split(".")) + b"\0"
    return struct.pack("!6H", 0, 0, 1, 0, 0, 0) + name + struct.pack("!HH", 12, 1)      # PTR, class IN


def ask(sock, seconds, local):
    """The answers that mention our service, for `seconds`: {source address: packet}."""
    found, end = {}, time.time() + seconds
    sock.sendto(query_packet(), (GROUP, PORT))
    while time.time() < end:
        try:
            msg, src = sock.recvfrom(9000)
        except socket.timeout:
            continue
        if msg[2] & 0x80 and SERVICE.split(".")[0].encode() in msg and src[0] != local:
            found[src[0]] = msg
    return found


def replay(adb, packet):
    """Sends the packet inside the emulator to the multicast DNS address, as the arcade sent it on the network."""
    with tempfile.NamedTemporaryFile(delete=False, suffix=".bin") as f:
        f.write(packet)
    try:
        subprocess.run(adb + ["push", f.name, REMOTE], check=True, capture_output=True, timeout=15)
        subprocess.run(adb + ["shell", f"timeout 3 nc -u -q 1 {GROUP} {PORT} < {REMOTE}"],
                       capture_output=True, timeout=15)
    finally:
        os.unlink(f.name)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--serial", default=None, help="adb device (default: the only one)")
    ap.add_argument("--local", default="0.0.0.0", help="this PC's address on the home network")
    ap.add_argument("--every", type=float, default=5, help="seconds between rounds")
    args = ap.parse_args()
    adb = [adb_path()] + (["-s", args.serial] if args.serial else [])

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("", PORT))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                 struct.pack("4s4s", socket.inet_aton(GROUP), socket.inet_aton(args.local)))
    if args.local != "0.0.0.0":
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(args.local))
    s.settimeout(0.3)
    print("relaying RetroPie-Web announcements into the emulator; Ctrl+C stops", flush=True)
    seen = set()
    try:
        while True:
            for src, packet in ask(s, 2.0, args.local).items():
                if src not in seen:
                    seen.add(src)
                    print(f"arcade at {src}: relaying its announcement", flush=True)
                replay(adb, packet)
            time.sleep(max(0, args.every - 2.0))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
