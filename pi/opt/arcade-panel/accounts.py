"""The panel's accounts, shared by control.py, arcade-panel-passwd and the RetroPie menu entry.

LOGIN_FILE holds one "username bcrypt-hash role [must-change]" line per account, readable by root only.
Roles: "admin" may do everything, "user" can watch and play. A line without a role was written before roles
existed and counts as admin. "must-change" marks a one-time (or first-install) password: until it is replaced,
that account can only choose a new one."""
import os
import re
import secrets

import bcrypt

import arcade_platform as P

LOGIN_FILE = os.environ.get("ARCADE_LOGIN_FILE", P.LOGIN_FILE)
ROLES = ("admin", "user")
ROLE_NAMES = {"admin": "administrator", "user": "regular user"}
USER_RE = re.compile(r"[A-Za-z0-9_.-]{1,32}")
PASSWORD_MIN, PASSWORD_MAX_BYTES = 8, 72  # bcrypt only uses the first 72 bytes
OTP_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"   # no 0/o or 1/l/i: easy to read out and to type


def parse(text):
    """{username: {"hash", "role", "change"}}, in file order."""
    users = {}
    for line in text.splitlines():
        parts = line.split()
        if 2 <= len(parts) <= 4 and USER_RE.fullmatch(parts[0]):
            flags = parts[2:]
            users[parts[0]] = {"hash": parts[1], "role": next((r for r in flags if r in ROLES), "admin"),
                               "change": "must-change" in flags}
    return users


def read(path=None):
    try:
        with open(path or LOGIN_FILE) as f:
            return parse(f.read())
    except FileNotFoundError:
        return {}


def write(users, path=None):
    """Write all accounts, atomically and readable by root only."""
    path = path or LOGIN_FILE
    os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
    tmp = path + ".new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        for name, a in users.items():
            f.write(f"{name} {a['hash']} {a['role']}{' must-change' if a['change'] else ''}\n")
    os.replace(tmp, path)


def admins(users):
    return sum(1 for a in users.values() if a["role"] == "admin")


def hash_password(password):
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(12)).decode()


def password_problem(password):
    """Why a new password is not acceptable, or None."""
    if len(password) < PASSWORD_MIN:
        return f"Use at least {PASSWORD_MIN} characters."
    if len(password.encode()) > PASSWORD_MAX_BYTES:
        return f"That password is too long (at most {PASSWORD_MAX_BYTES} bytes)."
    return None


def one_time_password():
    return "-".join("".join(secrets.choice(OTP_ALPHABET) for _ in range(4)) for _ in range(3))
