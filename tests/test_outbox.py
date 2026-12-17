"""Regression tests for the offline mock only."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from mathcheck.outbox import SimulatedInterruption, approve, dispatch, stage, status


class OutboxTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.day = "2030-01-07"
        self.box = self.root / "outbox"
        self.image = self.root / "mock.png"
        self.image.write_bytes(b"mock image bytes")
        (self.root / "report.csv").write_bytes(b"id,score\nA,1\n")
        self.text = dict(key="score", account="mock-a", target="mock-room-A",
                         phase="feedback", kind="text", value="1 分")
        self.items = [
            dict(self.text, key="photo", kind="image", value="mock.png"),
            self.text,
            dict(self.text, key="report", phase="daily", target="mock-office",
                 account="mock-b", kind="file", value="report.csv"),
        ]
        self.version = stage(self.root, self.day, self.items)
        self.plan = self.root, self.day, self.version

    def inbox(self):
        return closing(sqlite3.connect(self.box / "mock-inbox.sqlite3", isolation_level=None))

    def test_gate_and_readback(self):
        with self.assertRaises(ValueError):
            dispatch(*self.plan, "feedback")
        with self.assertRaises(ValueError):
            approve(*self.plan, "daily")
        with self.assertRaises(ValueError):
            approve(self.root, self.day, self.version[:8], "feedback")
        approve(*self.plan, "feedback")
        self.assertEqual(self.version, stage(self.root, self.day, self.items))
        counts = dispatch(*self.plan, "feedback")
        self.assertEqual(counts, {"feedback": {"total": 2, "verified": 2},
                                  "daily": {"total": 1, "verified": 0}})
        with self.assertRaises(ValueError):
            dispatch(*self.plan, "daily")
        approve(*self.plan, "daily")
        self.assertEqual(dispatch(*self.plan, "daily")["daily"]["verified"], 1)
        with self.inbox() as db:
            rows = db.execute("SELECT key, envelope, payload FROM messages ORDER BY id").fetchall()
        self.assertEqual([row[0] for row in rows], ["photo", "score", "report"])
        self.assertEqual(json.loads(rows[2][1])["target"], "mock-office")
        self.assertEqual(rows[0][2], self.image.read_bytes())
        self.assertEqual(rows[1][2], self.text["value"].encode())

    def test_resume_after_unacknowledged_delivery(self):
        approve(*self.plan, "feedback")
        with self.assertRaises(SimulatedInterruption):
            dispatch(*self.plan, "feedback", interrupt_after=2)
        self.assertEqual(status(*self.plan)["feedback"]["verified"], 1)
        with self.assertRaises(ValueError):
            approve(*self.plan, "daily")
        with self.inbox() as db:
            before = db.execute("SELECT id FROM messages ORDER BY id").fetchall()
        self.assertEqual(len(before), 2)
        for _ in range(2):
            counts = dispatch(*self.plan, "feedback", interrupt_after=1)
            self.assertEqual(counts["feedback"]["verified"], 2)
        with self.inbox() as db:
            self.assertEqual(db.execute("SELECT id FROM messages ORDER BY id").fetchall(), before)

    def test_pending_message_survives_restage(self):
        approve(*self.plan, "feedback")
        with self.assertRaises(SimulatedInterruption):
            dispatch(*self.plan, "feedback", interrupt_after=1)
        for field, value in [("account", "other"), ("target", "other"), ("phase", "daily")]:
            with self.assertRaises(ValueError):
                stage(self.root, self.day, [{**self.items[0], field: value}])
        changed = [self.items[0], dict(self.text, value="0 分"), self.items[2]]
        version = stage(self.root, self.day, changed)
        plan = self.root, self.day, version
        with self.assertRaises(ValueError):
            dispatch(*self.plan, "feedback")
        with self.assertRaises(ValueError):
            dispatch(*plan, "feedback")
        approve(*plan, "feedback")
        self.assertEqual(dispatch(*plan, "feedback")["feedback"]["verified"], 2)
        with self.assertRaises(ValueError):
            stage(self.root, self.day, self.items)
        with self.inbox() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone(), (2,))

    def test_nine_daily_items_resume_with_only_six_new_messages(self):
        daily = [dict(self.items[2], key=f"daily-{i}", target=target)
                 for i, target in enumerate(["office"] * 3 + ["A", "A", "B", "B", "C", "C"])]
        version = stage(self.root, self.day, [self.text, *daily])
        plan = self.root, self.day, version
        approve(*plan, "feedback")
        dispatch(*plan, "feedback")
        approve(*plan, "daily")
        with self.assertRaises(SimulatedInterruption):
            dispatch(*plan, "daily", interrupt_after=3)
        self.assertEqual(status(*plan)["daily"], {"total": 9, "verified": 2})
        with self.inbox() as db:
            prior = db.execute("SELECT id FROM messages WHERE key LIKE 'daily-%'").fetchall()
        self.assertEqual(len(prior), 3)
        counts = dispatch(*plan, "daily", interrupt_after=7)
        self.assertEqual(counts["daily"], {"total": 9, "verified": 9})
        with self.inbox() as db:
            final = db.execute("SELECT id FROM messages WHERE key LIKE 'daily-%'").fetchall()
        self.assertEqual(len(set(final) - set(prior)), 6)
        self.assertTrue(set(prior).issubset(final))

    def test_receipt_transaction_rollback_does_not_lose_delivery(self):
        approve(*self.plan, "feedback")
        ledger = self.box / "state.sqlite3"
        with closing(sqlite3.connect(ledger)) as db:
            db.execute("""CREATE TRIGGER interrupt BEFORE INSERT ON receipts
                WHEN NEW.key='score' BEGIN SELECT RAISE(ABORT,'test failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            dispatch(*self.plan, "feedback")
        self.assertEqual(status(*self.plan)["feedback"]["verified"], 0)
        with closing(sqlite3.connect(ledger)) as db:
            db.execute("DROP TRIGGER interrupt")
        counts = dispatch(*self.plan, "feedback", interrupt_after=1)
        self.assertEqual(counts["feedback"]["verified"], 2)
        with self.inbox() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone(), (2,))

    def test_order_and_restoring_previous_version_require_approval(self):
        approve(*self.plan, "feedback")
        other = stage(self.root, self.day, self.items[::-1])
        self.assertNotEqual(other, self.version)
        self.assertEqual(stage(self.root, self.day, self.items), self.version)
        with self.assertRaises(ValueError):
            dispatch(*self.plan, "feedback")

    def test_payload_and_manifest_changes_abort_entire_phase(self):
        approve(*self.plan, "feedback")
        self.image.write_bytes(b"different")
        with self.assertRaises(ValueError):
            dispatch(*self.plan, "feedback")
        new = stage(self.root, self.day, self.items)
        self.assertNotEqual(new, self.version)
        manifest = self.box / self.day / f"{new}.json"
        plan = self.root, self.day, new
        approve(*plan, "feedback")
        manifest.write_text(manifest.read_text(encoding="utf-8").replace(
            "mock-office", "other"), encoding="utf-8")
        with self.assertRaises(ValueError):
            dispatch(*plan, "feedback")
        with self.inbox() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone(), (0,))

    def test_corrupt_or_missing_readback_does_not_resend(self):
        approve(*self.plan, "feedback")
        dispatch(*self.plan, "feedback")
        with self.inbox() as db:
            db.execute("UPDATE messages SET payload=? WHERE key='score'", (b"0",))
        with self.assertRaises(ValueError):
            dispatch(*self.plan, "feedback")
        with self.inbox() as db:
            db.execute("DELETE FROM messages WHERE key='score'")
        with self.assertRaises(RuntimeError):
            dispatch(*self.plan, "feedback")
        with self.inbox() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone(), (1,))

    def test_reject_invalid_paths_and_entries(self):
        for value in ("../mock.png", "..\\mock.png", "root/../mock.png", "/mock.png",
                      "C:mock.png", "outbox/state.sqlite3", "missing", ".", "CON"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                stage(self.root, self.day, [dict(self.items[0], value=value)])
        for items in ([], [self.text, self.text], [dict(self.text, target=" ")],
                      [dict(self.text, phase="skip")], [dict(self.text, kind="send")]):
            with self.assertRaises(ValueError):
                stage(self.root, self.day, items)
        with self.assertRaises(ValueError):
            stage(self.root, "../escape", self.items)

    def test_days_are_isolated_and_writer_exclusive(self):
        approve(*self.plan, "feedback")
        with closing(sqlite3.connect(self.box / "state.sqlite3")) as db:
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(RuntimeError):
                dispatch(*self.plan, "feedback")
        dispatch(*self.plan, "feedback")
        other = "2030-01-08"
        version = stage(self.root, other, self.items)
        self.assertNotEqual(version, self.version)
        self.assertEqual(status(self.root, other, version)["feedback"]["verified"], 0)
        with self.assertRaises(ValueError):
            dispatch(self.root, other, version, "feedback")
