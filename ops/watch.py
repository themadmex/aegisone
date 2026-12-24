"""One Task Scheduler tick. Store only timestamps, incident labels and backup metadata."""
from datetime import datetime
from http.client import HTTPSConnection
import json
from pathlib import Path
import subprocess
import time
import uuid

import backup

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state.json"
QUEUE = ROOT / "alerts"
MINUTE = 60
HOUR = 3600


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data), encoding="utf-8")
    temp.replace(path)


def notify(label):
    QUEUE.mkdir(exist_ok=True)
    save(QUEUE / f"{int(time.time())}-{uuid.uuid4().hex}.json", {"event": label})


def transition(state, label, failing):
    alarms = state.setdefault("alarms", {})
    if bool(alarms.get(label)) != failing:
        notify(label + ("-failed" if failing else "-recovered"))
        alarms[label] = failing


def healthy():
    conn = HTTPSConnection("aegisone.echo1ict.com.ng", timeout=12)
    try:
        conn.request("GET", "/healthz", headers={"Cache-Control": "no-cache"})
        response = conn.getresponse()
        return response.status == 200 and json.loads(response.read(1024)) == {"status": "ok"}
    except Exception:
        return False
    finally:
        conn.close()


def mail_issue(since):
    # A single boolean from a time window. Never export audit rows.
    sql = ("SELECT EXISTS (SELECT 1 FROM public.audit_events "
           "WHERE action='invitation.unconfirmed' AND created_at >= to_timestamp("
           + str(int(since)) + "))")
    env = backup.source()
    env["PGOPTIONS"] = "-c default_transaction_read_only=on -c statement_timeout=3000"
    result = subprocess.run([backup.BIN / "psql.exe", "-XAtw", "-c", sql],
                            env=env, capture_output=True, timeout=20)
    if result.returncode or result.stdout.strip() not in (b"t", b"f"):
        raise RuntimeError("Mail signal unavailable")
    return result.stdout.strip() == b"t"


def check_archive(state, now):
    last = state.get("backup")
    age = now - datetime.fromisoformat(last["at"]).timestamp() if last else float("inf")
    if last and now >= state.get("verify_due", 0):
        try:
            path = backup.VAULT / last["file"]
            valid = backup.digest(path) == last["sha256"]
        except OSError:
            valid = False
        state["invalid"] = not valid
        state["verify_due"] = now + HOUR
        transition(state, "integrity", not valid)
    transition(state, "stale", age >= 24 * HOUR)
    if (age >= 12 * HOUR or state.get("invalid")) and now >= state.get("retry", 0):
        try:
            replacement = backup.backup()
        except Exception:
            state["retry"] = now + 30 * MINUTE
            transition(state, "backup", True)
        else:
            state.update(backup=replacement, invalid=False, retry=0, verify_due=now + HOUR)
            for label in ("integrity", "backup", "stale"):
                transition(state, label, False)


def tick(state, now):
    if now >= state.get("probe_due", 0):
        ok = healthy()
        failures = 0 if ok else state.get("failures", 0) + 1
        state.update(failures=failures, probe_due=now + (20 * MINUTE if ok or failures >= 3 else 55))
        transition(state, "availability", failures >= 3)
    if now >= state.get("mail_due", 0):
        try:
            issue = mail_issue(state.get("mail_since", now - 20 * MINUTE))
        except Exception:
            transition(state, "audit", True)
        else:
            transition(state, "audit", False)
            if issue:
                notify("invitation-unconfirmed")
            state["mail_since"] = now
        state["mail_due"] = now + 20 * MINUTE
    check_archive(state, now)
    state["heartbeat"] = now


if __name__ == "__main__":
    current = json.loads(STATE.read_text()) if STATE.exists() else {}
    tick(current, int(time.time()))
    save(STATE, current)
