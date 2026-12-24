"""Restore a trusted local archive to a new loopback database on a drill server."""
import argparse
import os
from pathlib import Path
import subprocess
from uuid import uuid4

import backup


def restore(path, port, user):
    if not 1024 <= port <= 65535 or port == 5432:
        raise ValueError("Use a dedicated drill port")
    backup.verify(path)
    name = "recovery_" + uuid4().hex
    connection = ["-h", "127.0.0.1", "-p", str(port), "-U", user, "-w"]
    # Never use the backup source or allow PGHOSTADDR or a service to override loopback.
    for key in list(os.environ):
        if key.upper().startswith("PG") and key.upper() not in ("PGPASSWORD", "PGPASSFILE"):
            del os.environ[key]
    subprocess.run([backup.BIN / "createdb.exe", *connection, "-T", "template0", name], check=True)
    print("New drill database", name, flush=True)
    backup.pipe([backup.AGE, "-d", "-i", "-", path],
                [backup.BIN / "pg_restore.exe", *connection, "--single-transaction",
                 "--exit-on-error", "-d", name], identity=backup.read(backup.ROOT / "identity.dpapi"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--user", required=True)
    args = parser.parse_args()
    restore(args.archive.resolve(strict=True), args.port, args.user)
