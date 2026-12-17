"""用标准库模拟依赖缺失、版本过低和字体缺失。"""

import io
import unittest
from contextlib import redirect_stdout
from importlib import import_module
from unittest.mock import MagicMock, patch

from mathcheck import doctor


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.modules = {name: MagicMock() for name in (
            "PIL", "PIL.Image", "PIL.ImageFont", "openpyxl", "mathcheck.render",
        )}
        self.modules["PIL"].__version__ = "10.4.0"
        self.modules["openpyxl"].__version__ = "3.1.5"
        self.modules["mathcheck.render"]._language.return_value = (None, False)
        self.loaded = []

    def load(self, name):
        self.loaded.append(name)
        if name == "sqlite3":
            return import_module(name)
        if name not in self.modules:
            raise ImportError("PRIVATE_DIRECTORY")
        return self.modules[name]

    def diagnose(self, expected, version=(3, 10, 0)):
        output = io.StringIO()
        with patch.object(doctor, "import_module", self.load), redirect_stdout(output):
            with patch.object(doctor.sys, "version_info", version):
                self.assertEqual(doctor.run(), expected)
        self.assertNotIn("PRIVATE_DIRECTORY", output.getvalue())
        return output.getvalue()

    def test_font_is_optional(self):
        self.assertIn("ASCII", self.diagnose(0))
        self.modules["mathcheck.render"]._language.return_value = ("PRIVATE_DIRECTORY", True)
        self.assertIn("中文字体可用", self.diagnose(0))

    def test_missing_packages_do_not_import_render(self):
        self.modules.clear()
        report = self.diagnose(1)
        for expected in ("Pillow", "openpyxl", "SQLite", "临时文件"):
            self.assertIn(expected, report)
        self.assertNotIn("mathcheck.render", self.loaded)

    def test_old_versions(self):
        self.assertIn("Python 3.10", self.diagnose(1, (3, 9, 19)))
        self.modules["PIL"].__version__ = "10.3.9"
        self.modules["openpyxl"].__version__ = "3.1.4"
        report = self.diagnose(1)
        self.assertIn("Pillow>=10.4", report)
        self.assertIn("openpyxl>=3.1.5", report)
        self.assertNotIn("mathcheck.render", self.loaded)

    def test_io_failures_are_redacted(self):
        with patch.object(doctor, "_sqlite", side_effect=ImportError("PRIVATE_DIRECTORY")):
            self.assertIn("[失败] SQLite", self.diagnose(1))
        with patch.object(doctor.tempfile, "TemporaryFile", side_effect=OSError("PRIVATE_DIRECTORY")):
            self.assertIn("[失败] 临时文件", self.diagnose(1))
