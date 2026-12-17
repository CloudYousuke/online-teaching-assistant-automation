"""Build an isolated intake folder for each review and scoring scenario."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from mathcheck import engine


SUN = "2030-01-06"
MON = "2030-01-07"
TUE = "2030-01-08"


def mark(q="p", ok=True, **extra):
    return dict(q=q, ok=ok, observed="2" if ok else "3", x=0.2, y=0.5) | extra


def page(day=MON, *answers, edition="初一上", revision=False):
    return dict(day=day, edition=edition, revision=revision, marks=list(answers) or [mark()])


class EngineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.images = self.root / "original"
        self.images.mkdir()
        self.config = dict(
            mode="practice", small="demo1", main="demo2",
            targets={"初一": "g1", "初二": "g2", "初三": "g3", "助理": "staff"},
            roster=[
                dict(id="A", name="甲", alias="01", grade="初一", rooms=["a", "pair"]),
                dict(id="B", name="乙", alias="02", grade="初一", rooms=["b", "pair"]),
            ],
        )
        self.question = dict(problem="1+1", answer="2", reason="整数相加", checked=True)
        self.bank = {"初一上/" + d: {"p": self.question.copy()} for d in (SUN, MON, TUE)}
        self.inbox, self.history, self.reviews = [], [], {}

    def submit(self, mid, *, room="a", at=MON + "T19:00:00+08:00", color=100, **extra):
        path = self.images / f"{room}-{mid}.png"
        Image.new("L", (32, 32), color).save(path)
        self.inbox.append(dict(id=mid, room=room, sender="demo", at=at, kind="image",
                               account="demo1", file=path.name) | extra)
        return room + "/" + mid

    def evaluate(self, day=MON):
        for name in ("config", "bank", "inbox", "history", "reviews"):
            path = self.root / f"{name}.json"
            path.write_text(json.dumps(getattr(self, name), ensure_ascii=False), encoding="utf8")
        _, _, self.scores, self.photos, self.changes, report = engine.evaluate(self.root, day)
        return report

    def review(self, key, *pages, day=MON, **extra):
        # Simulate an independent reviewer using only the public intake ticket.
        ticket = self.evaluate(day)["tickets"][key]
        pages = [dict(p, bank_sha256=ticket["bank"].get(p["edition"] + "/" + p["day"]))
                 for p in pages or (page(),)]
        rev = dict(binding=ticket["binding"], verified=True, evidence="已逐项比对原图",
                   classification="homework", student="A", pages=pages)
        self.reviews[key] = rev | extra
        return self.reviews[key]

    def test_cutoff_is_half_open_and_late_sunday_uses_submission_week(self):
        self.submit("early", at=SUN + "T22:00:59+08:00")
        late = self.submit("late", at=SUN + "T14:01:00Z")
        old = self.submit("old", at=MON + "T00:00:00+08:00", color=20)
        self.submit("next", at=MON + "T22:01:00+08:00")
        self.review(late, page(SUN, mark(ok=False)))
        self.review(old, page(SUN))
        report = self.evaluate()
        self.assertEqual(report["actions"], {"a/early": "earlier", late: "graded",
                                             old: "out_of_week", "a/next": "next_round"})
        self.assertEqual(set(report["tickets"][late]["bank"]), {"初一上/" + SUN})
        self.assertEqual(self.scores, {("A", SUN): 0})
        self.assertIn("a/next", self.evaluate(TUE)["tickets"])

    def test_mixed_week_and_two_paper_days_in_one_message(self):
        key = self.submit("two", at=TUE + "T18:00:00+08:00")
        self.review(key, page(SUN), page(MON, mark(ok=False)), page(TUE), day=TUE)
        report = self.evaluate(TUE)
        self.assertEqual(report["actions"][key], "graded_partial_week")
        self.assertEqual(self.scores, {("A", MON): 0, ("A", TUE): 1})
        self.assertEqual(len(self.photos), 1)
        self.assertEqual([m["ok"] for m in self.photos[0]["marks"]], [False, True])

    def test_same_iso_week_can_span_calendar_years(self):
        paper, arrival = "2030-12-30", "2031-01-01"
        self.bank["初一上/" + paper] = {"p": self.question.copy()}
        key = self.submit("newyear", at=arrival + "T18:00:00+08:00")
        self.review(key, page(paper), day=arrival)
        self.assertFalse(self.evaluate(arrival)["pending"])
        self.assertEqual(self.scores, {("A", paper): 1})

    def test_duplicate_transport_and_repeat_upload_are_counted_once(self):
        first, repeat = self.submit("1"), self.submit("2")
        self.inbox.append(self.inbox[0].copy())
        self.review(first)
        self.review(repeat)
        report = self.evaluate()
        self.assertEqual(report["counts"], {"graded": 1, "duplicate": 1})
        self.assertEqual(len(self.photos), 1)
        self.assertEqual(self.changes[0]["sources"], [first])
        self.assertEqual(self.scores, {("A", MON): 1})
        self.assertEqual(report, self.evaluate())
        self.inbox[-1]["sender"] = "another"
        with self.assertRaisesRegex(ValueError, "同一消息有冲突"):
            self.evaluate()

    def test_same_bytes_conflicting_review_requires_attention(self):
        first, second = self.submit("1"), self.submit("2")
        self.review(first)
        self.review(second, page(MON, mark(ok=False)))
        self.assertIn(second, self.evaluate()["pending"])
        self.assertLessEqual(len(self.photos), 1)

    def test_student_and_room_scope_for_same_id_and_same_image(self):
        a, b = self.submit("1"), self.submit("1", room="b")
        self.review(a)
        self.review(b, student="B")
        self.assertFalse(self.evaluate()["pending"])
        self.assertEqual(self.scores, {("A", MON): 1, ("B", MON): 1})
        self.assertEqual(len(self.photos), 2)
        self.reviews[a]["student"] = "B"
        self.assertIn(a, self.evaluate()["pending"])
        self.assertNotIn(("A", MON), self.scores)

    def test_multiple_students_require_explicit_identity_evidence(self):
        key = self.submit("pair", room="pair")
        rev = self.review(key, student="B")
        for signed, evidence in ((False, "有署名"), (True, "  ")):
            rev.update(signed=signed, identity_evidence=evidence)
            self.assertIn(key, self.evaluate()["pending"])
            self.assertFalse(self.changes)
        rev.update(signed=True, identity_evidence="原图署名乙")
        self.assertFalse(self.evaluate()["pending"])
        self.assertEqual(self.scores, {("B", MON): 1})

    def test_changes_to_bytes_message_roster_or_relevant_bank_revoke_review(self):
        key = self.submit("1")
        self.review(key)
        original = self.images / "a-1.png"
        data = original.read_bytes()
        report = self.evaluate()
        self.assertEqual(report["tickets"][key]["sha256"], hashlib.sha256(data).hexdigest())
        Image.new("L", (32, 32), 101).save(original)
        self.assertIn(key, self.evaluate()["pending"])
        self.assertFalse(self.changes)
        original.write_bytes(data)
        for record, field in ((self.inbox[0], "sender"), (self.config["roster"][0], "alias"),
                              (self.bank["初一上/" + MON]["p"], "reason")):
            with self.subTest(field=field):
                old = record[field]
                record[field] = "modified"
                self.assertIn(key, self.evaluate()["pending"])
                self.assertFalse(self.scores)
                record[field] = old
        self.bank["初一上/" + SUN]["p"]["reason"] = "只更正上周题目"
        self.assertFalse(self.evaluate()["pending"])
        self.assertEqual(self.scores, {("A", MON): 1})

    def test_missing_questions_are_pending_until_all_pages_arrive(self):
        self.bank["初一上/" + MON]["q"] = self.question.copy()
        first = self.submit("1")
        self.review(first)
        report = self.evaluate()
        self.assertIn("A/" + MON, report["pending"])
        self.assertEqual(report["actions"], {first: "pending"})
        self.assertEqual(report["counts"], {"pending": 1})
        self.assertFalse(self.photos)
        self.assertFalse(self.scores)
        self.assertFalse(self.changes)
        second = self.submit("2", color=101)
        self.review(second, page(MON, mark("q", False)))
        self.assertFalse(self.evaluate()["pending"])
        self.assertEqual(self.scores, {("A", MON): 0})
        self.assertEqual(self.changes[0]["sources"], [first, second])

    def test_one_student_day_in_multiple_rooms_needs_manual_routing(self):
        self.bank["初一上/" + MON]["q"] = self.question.copy()
        first = self.submit("1")
        second = self.submit("2", room="pair", color=101)
        self.review(first)
        self.review(second, page(MON, mark("q")), signed=True, identity_evidence="署名甲")
        report = self.evaluate()
        self.assertIn("A/" + MON, report["pending"])
        self.assertEqual(report["actions"], {first: "pending", second: "pending"})
        self.assertFalse(self.scores)
        self.assertFalse(self.photos)

    def test_partial_correction_uses_chronology_and_keeps_other_questions(self):
        self.bank["初一上/" + MON]["q"] = self.question.copy()
        fix = self.submit("fix", at=MON + "T20:00:00+08:00", color=22)
        first = self.submit("first")
        self.review(first, page(MON, mark(), mark("q", False)))
        rev = self.review(fix, page(MON, mark("q")))
        self.assertIn("A/" + MON, self.evaluate()["pending"])
        self.assertFalse(self.scores)
        rev["pages"][0]["revision"] = True
        self.assertFalse(self.evaluate()["pending"])
        self.assertEqual(self.scores, {("A", MON): 1})
        self.assertEqual(self.changes[0]["sources"], [first, fix])
        self.inbox[0]["at"] = self.inbox[1]["at"]
        self.review(fix, page(MON, mark("q"), revision=True))
        self.assertIn("A/" + MON, self.evaluate()["pending"])
        self.assertFalse(self.changes)

    def test_history_is_not_overwritten_without_a_valid_correction(self):
        key = self.submit("fix")
        rev = self.review(key, page(MON, revision=True))
        self.assertIn("A/" + MON, self.evaluate()["pending"])
        self.history.append(dict(student="A", day=MON, score=0))
        self.assertFalse(self.evaluate()["pending"])
        self.assertEqual(self.changes[0]["previous"], 0)
        self.assertEqual(self.scores, {("A", MON): 1})
        rev["pages"][0]["revision"] = False
        self.assertIn("A/" + MON, self.evaluate()["pending"])
        self.assertEqual(self.scores, {("A", MON): 0})
        self.history[0]["score"] = True
        with self.assertRaisesRegex(ValueError, "历史日分"):
            self.evaluate()

    def test_invalid_evidence_questions_and_coordinates_never_award_credit(self):
        key = self.submit("bad")
        rev = self.review(key)
        p = rev["pages"][0]
        for marks in ([], [mark(), mark()], [mark("unknown")], [mark(ok=1)],
                      [mark(x=-0.1)], [mark(y=True)], [mark(x=10**400)], [mark(observed=" ")]):
            with self.subTest(marks=marks):
                p["marks"] = marks
                self.assertIn(key, self.evaluate()["pending"])
                self.assertFalse(self.changes)
        p["marks"] = [mark()]
        for field, value in (("verified", 1), ("evidence", ""), ("classification", "unknown")):
            old, rev[field] = rev[field], value
            self.assertIn(key, self.evaluate()["pending"])
            self.assertFalse(self.scores)
            rev[field] = old
        del self.bank["初一上/" + MON]
        self.assertIn(key, self.evaluate()["pending"])
        self.assertFalse(self.scores)

    def test_non_homework_question_and_unrecognized_kind_do_not_score(self):
        key = self.submit("other")
        self.submit("ask", kind="question", text="还有别的解法吗？")
        self.submit("note", kind="note")
        self.submit("unknown", kind="audio")
        self.review(key, classification="other")
        report = self.evaluate()
        self.assertEqual(report["questions"], [{"source": "a/ask", "text": "还有别的解法吗？"}])
        self.assertEqual(report["actions"][key], "non_homework")
        self.assertEqual(set(report["pending"]), {"a/unknown"})
        self.assertFalse(self.scores)
        self.assertFalse(self.photos)

    def test_untrusted_source_or_unchecked_bank_cannot_enter_review(self):
        key = self.submit("outside", file="../outside.png")
        Image.new("L", (32, 32), 100).save(self.root / "outside.png")
        self.assertNotIn(key, self.evaluate()["tickets"])
        self.assertFalse(self.photos)
        self.inbox[0]["account"] = "demo2"
        with self.assertRaisesRegex(ValueError, "来源账号"):
            self.evaluate()
        self.inbox[0]["account"] = "demo1"
        self.bank["初一上/" + MON]["p"]["checked"] = False
        with self.assertRaisesRegex(ValueError, "复核标准答案"):
            self.evaluate()
