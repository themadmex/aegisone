"""Offline simulations. No database, Windows credentials or network required."""
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import backup
import dispatch
import watch


class Operations(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for module in [watch, dispatch]:
            self.enterContext(patch.multiple(module, ROOT=self.root, STATE=self.root / "state.json",
                                             QUEUE=self.root / "alerts"))
        self.enterContext(patch.object(backup, "VAULT", self.root))
        self.events = self.enterContext(patch.object(watch, "notify"))
        self.now = 1800000000
        self.state = {"mail_due": self.now + 9999}

    def labels(self):
        return [item.args[0] for item in self.events.call_args_list]

    def test_outage_and_recovery(self):
        with patch.object(watch, "healthy", side_effect=[False]*4 + [True]), patch.object(watch, "check_archive"):
            for offset in (0, 60, 120, 1320, 2520):
                watch.tick(self.state, self.now + offset)
                if offset < 120:
                    self.events.assert_not_called()
        self.assertEqual(self.labels(), ["availability-failed", "availability-recovered"])

    def test_mail_signal_retries_from_last_success(self):
        state = {"probe_due": self.now + 9999, "mail_since": self.now - 500}
        with patch.object(watch, "mail_issue", side_effect=[RuntimeError(), True]) as query, patch.object(watch, "check_archive"):
            watch.tick(state, self.now)
            watch.tick(state, self.now + 1200)
        self.assertEqual(query.call_args.args, (self.now - 500,))
        self.assertEqual(self.labels(), ["audit-failed", "audit-recovered", "invitation-unconfirmed"])

    def test_corruption_and_stale_archive_retry(self):
        stamp = datetime.fromtimestamp(self.now - 86400, timezone.utc).isoformat()
        (self.root / "old").write_bytes(b"corrupt")
        self.state["backup"] = dict(at=stamp, file="old", sha256="wrong")
        with patch.object(backup, "backup", side_effect=[OSError(), {"file": "new"}]) as run:
            for offset in (0, 60, 1800):
                watch.check_archive(self.state, self.now + offset)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(self.labels(), ["integrity-failed", "stale-failed", "backup-failed",
                                         "integrity-recovered", "backup-recovered", "stale-recovered"])

    def test_retention_requires_verified_replacement(self):
        expired = self.root / "aegis-20200101T000000Z.dump.age"
        unrelated = self.root / "other.dump.age"
        expired.touch()
        unrelated.touch()

        def fake_dump(producer, consumer, **kwargs):
            Path(consumer[-1]).write_bytes(b"synthetic")

        with patch.object(backup, "source", return_value={}), patch.object(backup, "pipe", fake_dump), \
                patch.object(backup, "verify", side_effect=[RuntimeError(), None]):
            self.assertRaises(RuntimeError, backup.backup)
            self.assertTrue(expired.exists())
            self.assertFalse(list(self.root.glob("*.partial")))
            backup.backup()
        self.assertFalse(expired.exists())
        self.assertTrue(unrelated.exists())

    def test_ack_only_known_signals_and_stale_monitor(self):
        dispatch.ack("heartbeat", "monitor-failed")
        self.assertEqual(list(dispatch.pending()), [])
        watch.save(watch.STATE, {"heartbeat": watch.time.time()})
        dispatch.ack("heartbeat", "monitor-recovered")
        watch.QUEUE.mkdir()
        key = "1798094477-" + "a"*32
        watch.save(watch.QUEUE / (key + ".json"), {"event": "test"})
        self.assertRaises(ValueError, dispatch.ack, "../state", "test")
        dispatch.ack(key, "test")
        self.assertEqual(list(dispatch.pending()), [])
