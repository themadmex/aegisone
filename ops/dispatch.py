"""List sanitized signals for the Outlook dispatcher, or acknowledge a delivered one."""
import argparse
import json
from pathlib import Path
import re
import time

from watch import QUEUE, STATE, save

ROOT = Path(__file__).resolve().parent
VALID = re.compile(r"(?:availability|integrity|stale|backup|audit|monitor)-(?:failed|recovered)|invitation-unconfirmed|test")
ID = re.compile(r"[0-9]{10}-[0-9a-f]{32}")


def pending():
    try:
        age = time.time() - json.loads(STATE.read_text())["heartbeat"]
        stale = not 0 <= age <= 900
    except (OSError, ValueError, TypeError, KeyError):
        stale = True
    marker = ROOT / "monitor.json"
    if stale != marker.exists():
        yield "heartbeat", "monitor-failed" if stale else "monitor-recovered"
    for path in sorted(QUEUE.glob("*.json")):
        if not ID.fullmatch(path.stem) or path.is_symlink():
            continue
        label = json.loads(path.read_text())["event"]
        if not VALID.fullmatch(label):
            raise ValueError("Unknown incident label")
        yield path.stem, label


def ack(key, label):
    if (key, label) not in pending():
        raise ValueError("Event no longer pending")
    if key == "heartbeat":
        marker = ROOT / "monitor.json"
        if label == "monitor-failed":
            save(marker, {})
        else:
            marker.unlink()
    else:
        (QUEUE / (key + ".json")).unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ack", nargs=2)
    args = parser.parse_args()
    if args.ack:
        ack(*args.ack)
    else:
        print(json.dumps(list(pending())))
