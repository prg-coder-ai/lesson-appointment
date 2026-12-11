# -*- coding: utf-8 -*-
import shutil
import tempfile
import unittest
from pathlib import Path

from app import cli, settings


class CliCheckConfigTest(unittest.TestCase):
    def test_happy_path_e02s01(self):
        code = cli.run_check_config(["--check-config", "--shot", "E02_S01"])
        self.assertEqual(code, 0)

    def test_missing_shot_returns_config_error(self):
        code = cli.run_check_config(["--check-config", "--shot", "E00_S00"])
        self.assertEqual(code, 2)

    def _run_with_invalid(self, fixture_name: str, shot_name: str) -> int:
        with tempfile.TemporaryDirectory() as tmp:
            action_dir = Path(tmp)
            shutil.copy(settings.DIR_TESTS / "fixtures" / "invalid" / fixture_name, action_dir / f"{shot_name}.json")
            original = settings.DIR_ACTION
            settings.DIR_ACTION = action_dir
            try:
                return cli.run_check_config(["--check-config", "--shot", shot_name])
            finally:
                settings.DIR_ACTION = original

    def test_bad_json_returns_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            action_dir = Path(tmp)
            (action_dir / "E97_S01.json").write_text('{ "shot": "E97_S01", ', encoding="utf-8")
            original = settings.DIR_ACTION
            settings.DIR_ACTION = action_dir
            try:
                self.assertEqual(cli.run_check_config(["--check-config", "--shot", "E97_S01"]), 2)
            finally:
                settings.DIR_ACTION = original

    def test_title_long_returns_2(self):
        self.assertEqual(self._run_with_invalid("title_long.json", "E99_S01"), 2)

    def test_overrun_returns_2(self):
        self.assertEqual(self._run_with_invalid("overrun.json", "E98_S01"), 2)


if __name__ == "__main__":
    unittest.main()