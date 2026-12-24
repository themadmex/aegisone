"""Stream a consistent PostgreSQL dump directly to age and authenticate before publishing."""
from datetime import datetime, timezone, timedelta
import hashlib
import os
from pathlib import Path
import subprocess as sp
from urllib.parse import unquote, urlsplit

from vault import read

ROOT = Path(__file__).resolve().parent
VAULT = ROOT / "backups"
BIN = ROOT / "pgsql" / "bin"
AGE = ROOT / "age.exe"
UTC = timezone.utc


def source():
    url = urlsplit(read(ROOT / "source.dpapi").decode())
    # Do not inherit alternate database services, connection options or passwords.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PG")}
    return dict(env, PGHOST=url.hostname, PGPORT="5432", PGDATABASE=unquote(url.path[1:]),
                PGUSER=unquote(url.username), PGPASSWORD=unquote(url.password),
                PGSSLMODE="verify-full", PGSSLROOTCERT=str(ROOT / "cacert.pem"), PGCONNECT_TIMEOUT="10",
                PGAPPNAME="AegisOne backup", PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=300000")


def pipe(producer, consumer, *, env=None, identity=None, timeout=600):
    with sp.Popen(producer, env=env, stdout=sp.PIPE, stderr=sp.DEVNULL,
                  stdin=sp.PIPE if identity else sp.DEVNULL) as p:
        try:
            if identity:
                p.stdin.write(identity)
                p.stdin.close()
            with sp.Popen(consumer, stdin=p.stdout, stdout=sp.DEVNULL, stderr=sp.DEVNULL) as q:
                p.stdout.close()
                try:
                    if q.wait(timeout=timeout) or p.wait(timeout=15):
                        raise RuntimeError("Backup pipeline failed")
                finally:
                    if q.poll() is None:
                        q.kill()
        finally:
            if p.poll() is None:
                p.kill()


def verify(path):
    pipe([AGE, "-d", "-i", "-", path],
         [BIN / "pg_restore.exe", "--file", os.devnull, "--exit-on-error"],
         identity=read(ROOT / "identity.dpapi"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def backup():
    VAULT.mkdir(exist_ok=True)
    start = datetime.now(UTC)
    dest = VAULT / start.strftime("aegis-%Y%m%dT%H%M%SZ.dump.age")
    partial = dest.with_suffix(".partial")
    if dest.exists() or partial.exists():
        raise FileExistsError("Archive name already exists")
    try:
        pipe([BIN / "pg_dump.exe", "-w", "-Fc", "--lock-wait-timeout=2s"],
             [AGE, "-R", ROOT / "recipient.txt", "-o", partial], env=source())
        verify(partial)
        fingerprint = digest(partial)
        partial.rename(dest)
    finally:
        partial.unlink(missing_ok=True)
    # Only expire archives created by this job, and only after a verified replacement.
    for path in VAULT.glob("aegis-????????T??????Z.dump.age"):
        try:
            stamp = datetime.strptime(path.name, "aegis-%Y%m%dT%H%M%SZ.dump.age").replace(tzinfo=UTC)
        except ValueError:
            continue
        if stamp < start - timedelta(days=30) and path.is_file() and not path.is_symlink():
            path.unlink()
    return {"at": start.isoformat(), "file": dest.name, "sha256": fingerprint, "bytes": dest.stat().st_size}
