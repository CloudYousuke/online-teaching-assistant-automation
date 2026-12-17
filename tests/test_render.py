"""用临时文件核对图片、参与统计与助理表格。"""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook
from PIL import Image

from mathcheck import render


class RenderTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.roster = [
            {"id": "=1+1", "name": "=2+2", "grade": "初一", "alias": "A"},
            {"id": "002", "name": "+private", "grade": "初一", "alias": "B"},
            {"id": "003", "name": "@private", "grade": "初二", "alias": "C"},
        ]
        self.scores = {
            ("=1+1", "2025-12-24"): 1,  # 双周之外
            ("=1+1", "2025-12-25"): 1,
            ("=1+1", "2025-12-31"): 1,
            ("=1+1", "2026-01-01"): 1,
            ("=1+1", "2026-01-07"): 0,
            ("003", "2026-01-07"): 1,
            ("002", "2026-01-08"): 1,  # 未来记录
        }

    def test_annotation_orients_first_and_protects_source(self):
        src = self.out / "original.jpg"
        exif = Image.Exif()
        exif[274] = 6  # 顺时针旋转 90 度
        Image.new("RGB", (300, 200), "white").save(src, exif=exif)
        before = src.read_bytes()
        dest = self.out / "checked.png"
        marks = [{"x": .25, "y": .5, "ok": False}, {"x": .75, "y": .5, "ok": True}]
        render.annotate(src, dest, marks)
        self.assertEqual(before, src.read_bytes())
        with Image.open(dest) as marked:
            self.assertEqual(marked.size, (200, 300))
            self.assertLess(marked.getpixel((50, 150))[1], 80)
            self.assertLess(marked.getpixel((146, 159))[1], 80)
        with self.assertRaises(ValueError):
            render.annotate(src, src, marks)
        for bad in ({"x": 1.1}, {"y": float("nan")}, {"ok": "false"}):
            with self.assertRaises(ValueError):
                render.annotate(src, dest, [marks[0] | bad])

    def test_daily_privacy_counts_and_literal_excel_cells(self):
        with patch.object(render, "_table", wraps=render._table) as draw:
            files = render.reports(self.out, "2026-01-07", self.roster, self.scores)
        self.assertEqual(set(files), {"初一", "初二", "初三", "助理", "Excel"})
        for kind, path in files.items():
            if kind != "Excel":
                with Image.open(path) as png:
                    png.verify()
        rows = [call.args[7] for call in draw.call_args_list]
        self.assertEqual(rows[0], [["A", 0, 4], ["B", None, 0]])
        self.assertEqual(rows[1], [["C", 1, 1]])
        self.assertEqual(rows[2], [])
        self.assertEqual(rows[3][-1][1:], [3, 2, 1, 1])
        for student in self.roster:
            self.assertNotIn(student["name"], repr(rows))
        book = load_workbook(files["Excel"])
        self.addCleanup(book.close)
        sheet = book.active
        self.assertFalse(any(c.data_type == "f" for row in sheet for c in row))
        header, first, second, third = list(sheet.values)
        self.assertEqual(header[-1], "2026-01-07")
        self.assertEqual(first[:4], ("=1+1", "=2+2", "初一", 4))
        self.assertEqual(first[-1], 0)
        self.assertEqual(second[:4], ("002", "+private", "初一", 0))
        self.assertIsNone(second[-1])
        self.assertEqual(third[-1], 1)

    def test_blank_day_and_font_fallback(self):
        with patch.object(render, "_font_file", return_value=None):
            files = render.reports(self.out, "2026-02-01", self.roster, {})
            book = load_workbook(files["Excel"])
            self.addCleanup(book.close)
            self.assertEqual(book.active["E1"].value, "2026-02-01")
            self.assertIsNone(book.active["E2"].value)
            self.roster[0]["alias"] = "小甲"
            with self.assertRaisesRegex(ValueError, "MATHCHECK_FONT"):
                render.reports(self.out, "2026-02-01", self.roster, {})

    def test_repeated_reports_have_stable_attachment_bytes(self):
        def export():
            files = render.reports(self.out, "2026-01-07", self.roster, self.scores)
            return {key: path.read_bytes() for key, path in files.items()}

        before = export()
        with patch("time.time", return_value=datetime(2030, 1, 1).timestamp()):
            self.assertEqual(before, export())

    def test_biweekly_inclusive_boundaries_zero_and_missing(self):
        with patch.object(render, "_table", wraps=render._table) as draw:
            files = render.biweekly(self.out, "2026-01-07", self.roster, self.scores)
        self.assertEqual(set(files), {"初一", "初二", "初三"})
        headers, _, rows = draw.call_args_list[0].args[5:8]
        self.assertEqual((headers[2], headers[16]), ("12/25", "01/07"))
        self.assertEqual(rows[0], ["A", 3, 1, *[None] * 5, 1, 2, 1, *[None] * 5, 0, 1])
        self.assertEqual(rows[1], ["B", 0, *[None] * 7, 0, *[None] * 7, 0])
