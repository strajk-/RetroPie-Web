"""Asks the network which RetroPie-Web arcades are there (DNS-SD over multicast DNS, _retropie-web._tcp), the way
the app does, and prints each answer: name, address, port. For checking an arcade's announcement from a PC.

usage: python mdns_query.py [seconds] [this PC's address on the home network]
The address picks the network adapter on PCs with several (Wi-Fi, Ethernet, WSL, Docker, Hyper-V).
"""
import socket
import struct
import sys
import time

GROUP, PORT = "224.0.0.251", 5353
SERVICE = "_retropie-web._tcp.local"


def name_bytes(name):
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"


def read_name(msg, pos):
    """A DNS name at pos (following compression pointers): (name, position after it)."""
    labels, end = [], None
    while True:
        n = msg[pos]
        if n & 0xC0 == 0xC0:
            if end is None:
                end = pos + 2
            pos = ((n & 0x3F) << 8) | msg[pos + 1]
            continue
        if n == 0:
            return ".".join(labels), (end if end is not None else pos + 1)
        labels.append(msg[pos + 1:pos + 1 + n].decode(errors="replace"))
        pos += 1 + n


def records(msg):
    """Every resource record in a DNS message: (name, type, data start, data length)."""
    qd, an, ns, ar = struct.unpack("!4H", msg[4:12])
    pos = 12
    for _ in range(qd):
        _, pos = read_name(msg, pos)
        pos += 4
    out = []
    for _ in range(an + ns + ar):
        name, pos = read_name(msg, pos)
        rtype, _, _, rdlen = struct.unpack("!HHIH", msg[pos:pos + 10])
        pos += 10
        out.append((name, rtype, pos, rdlen))
        pos += rdlen
    return out


def main():
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 4
    local = sys.argv[2] if len(sys.argv) > 2 else "0.0.0.0"
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("", PORT))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, struct.pack("4s4s", socket.inet_aton(GROUP), socket.inet_aton(local)))
    if local != "0.0.0.0":
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local))
    s.settimeout(0.5)
    query = struct.pack("!6H", 0, 0, 1, 0, 0, 0) + name_bytes(SERVICE) + struct.pack("!HH", 12, 1)   # PTR, IN
    found, end, next_query = {}, time.time() + seconds, 0
    while time.time() < end:
        if time.time() >= next_query:
            s.sendto(query, (GROUP, PORT))
            next_query = time.time() + 1.5
        try:
            msg, src = s.recvfrom(9000)
        except socket.timeout:
            continue
        if not msg[2] & 0x80:                # a query, not an answer
            continue
        try:
            recs = records(msg)
        except (IndexError, struct.error):
            continue
        if not any(SERVICE in n or (t == 12 and SERVICE in read_name(msg, p)[0]) for n, t, p, _ in recs):
            continue
        port = next((struct.unpack("!H", msg[p + 4:p + 6])[0] for n, t, p, _ in recs if t == 33), None)
        addr = next((socket.inet_ntoa(msg[p:p + 4]) for n, t, p, l in recs if t == 1 and l == 4), None)
        inst = next((read_name(msg, p)[0] for n, t, p, _ in recs if t == 12), None)
        key = (inst, addr, port)
        if key not in found:
            found[key] = src[0]
            print(f"{inst}  address {addr}  port {port}  (answer from {src[0]})", flush=True)
    if not found:
        print("no RetroPie-Web arcade answered")


if __name__ == "__main__":
    main()
