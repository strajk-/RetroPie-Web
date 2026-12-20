"""The devices paired with the panel through the app (android/ in the repository): TVs, phones, tablets.

A device pairs by showing a code that an administrator enters on the Devices page; it then gets a key, once, and
signs in with that key until an administrator unpairs it. Pairing always makes it a regular user; an administrator
can give it the administrator role later.

DEVICES_FILE, readable by root only, holds them as JSON: {id: {"name", "model", "role", "key" (SHA-256 of the
device's key, never the key itself), "paired" and "seen" (Unix times), "ip" (where it last signed in from)}}."""
import hashlib
import json
import os
import secrets

import arcade_platform as P

DEVICES_FILE = os.environ.get("ARCADE_DEVICES_FILE", P.DEVICES_FILE)
ROLES = ("admin", "user")
NAME_MAX = 40


def read(path=None):
    try:
        with open(path or DEVICES_FILE) as f:
            data = json.load(f)
    except (FileNotFoundError, ValueError):
        return {}
    return {i: d for i, d in data.items() if isinstance(d, dict) and d.get("key") and d.get("role") in ROLES}


def write(devices, path=None):
    """Write all devices, atomically and readable by root only."""
    path = path or DEVICES_FILE
    os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
    tmp = path + ".new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(devices, f, indent=1)
    os.replace(tmp, path)


def new_key():
    return secrets.token_urlsafe(32)


def key_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def new_id(devices):
    while True:
        i = secrets.token_hex(4)
        if i not in devices:
            return i


def clean_name(name):
    """A device's name as shown in the panel: printable, one line, at most NAME_MAX characters."""
    name = " ".join("".join(c for c in str(name or "") if c.isprintable()).split())
    return name[:NAME_MAX]
