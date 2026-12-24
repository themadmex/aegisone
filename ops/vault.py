"""Windows-only secret enrollment. Keep all files in a private, non-repository directory."""
import ctypes as c
from ctypes import wintypes as w
from getpass import getpass
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit


class Blob(c.Structure):
    _fields_ = [("size", w.DWORD), ("data", c.c_void_p)]


def dpapi(value, *, decrypt=False):
    buf = c.create_string_buffer(value)
    source = Blob(len(value), c.addressof(buf))
    dest = Blob()
    crypto = c.windll.crypt32
    fn = crypto.CryptUnprotectData if decrypt else crypto.CryptProtectData
    if not fn(c.byref(source), None, None, None, None, 1, c.byref(dest)):
        raise OSError("DPAPI protection failed")
    try:
        return c.string_at(dest.data, dest.size)
    finally:
        c.memset(dest.data, 0, dest.size)
        c.windll.kernel32.LocalFree(c.c_void_p(dest.data))


def save(path, value):
    encrypted = dpapi(value)
    if dpapi(encrypted, decrypt=True) != value:
        raise RuntimeError("Secret round-trip failed")
    with path.open("xb") as stream:
        stream.write(encrypted)


def read(path):
    return dpapi(path.read_bytes(), decrypt=True)


def enroll(root):
    config = root / "source.dpapi"
    if config.exists():
        raise RuntimeError("Source already enrolled")
    raw = getpass("Direct PostgreSQL URL (hidden): ")
    parsed = urlsplit(raw)
    if (parsed.scheme not in ("postgres", "postgresql") or not parsed.password
            or not parsed.hostname or not parsed.hostname.endswith(".neon.tech")
            or "-pooler." in parsed.hostname or parsed.port not in (None, 5432)
            or not parsed.username or not parsed.path.strip("/")):
        raise ValueError("Expected direct Neon database URL")
    key = root / "identity.dpapi"
    if not key.exists():
        identity = subprocess.check_output([root / "age-keygen.exe"], stderr=subprocess.DEVNULL)
        save(key, identity)
    recipient = subprocess.check_output([root / "age-keygen.exe", "-y"], input=read(key))
    if not recipient.startswith(b"age1"):
        raise ValueError("Invalid age recipient")
    (root / "recipient.txt").write_bytes(recipient)
    save(config, raw.encode())
    print("Protected enrollment verified", flush=True)


if __name__ == "__main__":
    try:
        enroll(Path(__file__).resolve().parent)
    except Exception as error:
        print("Enrollment failed", type(error).__name__)
        sys.exit(1)
