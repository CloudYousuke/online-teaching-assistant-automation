import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from mathcheck import demo, outbox, pipeline
from mathcheck.engine import put, read


class FullRehearsal(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "demo"
        self.day = demo.DAY
        demo.build(self.root)
        self.run_dir = self.root / "runs" / self.day

    def prepare(self):
        return pipeline.prepare(self.root, self.day)

    def manifest(self, v):
        return read(self.root / "outbox" / self.day / f"{v}.json")["items"]

    def test_ordinary_round_replays_without_double_sending(self):
        r = self.prepare()
        self.assertEqual((r["participants"], r["zero"], r["questions"]), (3, 1, 1))
        self.assertEqual(len(read(self.run_dir / "scores.json")), 4)
        self.assertEqual(len(list((self.run_dir / "corrected").glob("*/marked.png"))), 5)
        v = r["version"]
        params = self.root, self.day, v
        plan = self.manifest(v)
        self.assertEqual([i["kind"] for i in plan if i["target"] == "room-A"],
                         ["image"] * 3 + ["text"] * 2)
        self.assertEqual([i["value"] for i in plan if i["key"].startswith("score/")],
                         ["4月7日 1分", "4月8日 1分", "4月8日 0分", "4月8日 1分"])
        self.assertEqual([i["target"] for i in plan if i["kind"] == "file"], ["assistant"])
        for phase in outbox.PHASES:
            outbox.approve(*params, phase)
            with self.assertRaises(outbox.SimulatedInterruption):
                outbox.dispatch(*params, phase, interrupt_after=3)
            outbox.dispatch(*params, phase)
        self.assertEqual(self.prepare(), r)
        for phase in outbox.PHASES:
            self.assertEqual(outbox.dispatch(*params, phase)[phase]["verified"], 9)
        with closing(sqlite3.connect(self.root / "outbox/mock-inbox.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone(), (18,))

    def test_missing_review_blocks_everything(self):
        put(self.root / "reviews.json", {})
        self.assertFalse(self.prepare()["ready"])
        self.assertFalse((self.root / "outbox").exists())
        self.assertEqual(len(read(self.run_dir / "audit.json")["tickets"]), 7)

    def test_changed_evidence_voids_approval(self):
        v = self.prepare()["version"]
        params = self.root, self.day, v
        outbox.approve(*params, "feedback")
        path = self.root / "reviews.json"
        rev = read(path)
        rev["room-A/m01"]["evidence"] += "复验"
        put(path, rev)
        with self.assertRaises(ValueError):
            pipeline.check(*params)
        v2 = self.prepare()["version"]
        self.assertNotEqual(v, v2)
        with self.assertRaises(ValueError):
            outbox.dispatch(self.root, self.day, v2, "feedback")

    def test_private_room_keeps_credit_without_reply(self):
        path = self.root / "config.json"
        cfg = read(path)
        cfg["private_rooms"] = ["room-A"]
        put(path, cfg)
        r = self.prepare()
        self.assertEqual(r["participants"], 3)
        self.assertFalse(any(i["target"] == "room-A" for i in self.manifest(r["version"])))

    def test_no_overwrite_and_stale_scores_rejected(self):
        with self.assertRaises(FileExistsError):
            demo.build(self.root)
        v = self.prepare()["version"]
        put(self.run_dir / "scores.json", [])
        with self.assertRaises(ValueError):
            pipeline.check(self.root, self.day, v)
