import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_loop import check, config

LIMITS = dict.fromkeys(config.LIMITS, 1)


class CheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def check(self, commands, minutes=1):
        settings = dict.fromkeys(config.KEYS) | {"checks": commands, "limits": LIMITS | {"check_minutes": minutes}}
        (self.root / "loop.json").write_text(json.dumps(settings), encoding="utf-8")
        return check.run(self.root)

    def test_every_command_must_pass(self):
        self.assertTrue(self.check({"a": "true", "b": "true"}).ok)
        result = self.check({"a": "false", "b": "true"})
        self.assertFalse(result.ok)
        self.assertIn("FAIL  a", result.report)
        self.assertIn("pass  b", result.report)

    def test_unknown_command_fails(self):
        self.assertFalse(self.check({"a": "no-such-command-here"}).ok)

    def test_command_that_hangs_fails(self):
        result = self.check({"a": "sleep 30"}, minutes=0.005)
        self.assertFalse(result.ok)
        self.assertIn("took longer than", result.report)

    def test_no_tests_fails_even_with_exit_code_0(self):
        result = self.check({"tests": "echo 'Ran 0 tests in 0.000s'"})
        self.assertFalse(result.ok)
        self.assertIn("no tests ran", result.report)

    def test_skipped_tests_do_not_count(self):
        (self.root / "test").mkdir()
        (self.root / "test/test_x.py").write_text(
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_a(self): pass\n"
            "    @unittest.skip('later')\n"
            "    def test_b(self): pass\n",
            encoding="utf-8",
        )
        result = self.check({"tests": "python3 -m unittest discover -s test"})
        self.assertEqual((result.ok, result.tests), (True, 1))

    def test_no_compiled_files_stay_behind(self):
        (self.root / "kernel").mkdir()
        (self.root / "kernel/__init__.py").write_text("", encoding="utf-8")
        with mock.patch.dict(os.environ):
            os.environ.pop("PYTHONDONTWRITEBYTECODE", None)
            self.assertTrue(self.check({"import": "python3 -c 'import kernel'"}).ok)
        self.assertEqual([path.name for path in (self.root / "kernel").iterdir()], ["__init__.py"])


if __name__ == "__main__":
    unittest.main()
