# -*- coding: utf-8 -*-
import json
import tempfile
import unittest
from pathlib import Path

from app import config_loader as loader
from app import settings
from app.errors import ConfigError


class ConfigLoaderTest(unittest.TestCase):
    def test_load_shot_legacy_normalized(self):
        shot = loader.load_shot("E02_S01")
        self.assertEqual(shot.normalized_from, "legacy")
        self.assertEqual(shot.shot, "E02_S01")
        self.assertEqual(shot.episode, 2)
        self.assertGreater(len(shot.fingerprint), 20)

    def test_timeline_sorted_by_at(self):
        shot = loader.load_shot("E02_S01")
        ats = [s.at for s in shot.timeline]
        self.assertEqual(ats, sorted(ats))

    def test_fingerprint_stable(self):
        a = loader.load_shot("E02_S01").fingerprint
        b = loader.load_shot("E02_S01").fingerprint
        self.assertEqual(a, b)
        self.assertEqual(len(a), 64)

    def test_load_roles_and_environment(self):
        roles = loader.load_roles()
        self.assertIn("platform_admin", roles)
        self.assertIn("guest", roles)
        self.assertIn("composite.login", roles["guest"].forbidden_actions)
        self.assertEqual(roles["platform_admin"].credential_keys, ("account", "password"))
        env = loader.load_environment()
        self.assertEqual(env.video.get("width"), 1920)
        self.assertEqual(env.video.get("fps"), 25)
        self.assertIn("login", env.entrypoints)

    def test_fingerprint_ignores_unrelated_selector(self):
        base = loader.load_shot("E02_S01").fingerprint
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "teacher.json").write_text('{"schemaVersion": 1, "page": "teacher", "controls": {}}', encoding="utf-8")
            original = settings.DIR_SELECTORS
            settings.DIR_SELECTORS = d
            try:
                self.assertEqual(loader.load_shot("E02_S01").fingerprint, base)
            finally:
                settings.DIR_SELECTORS = original

    def test_read_json_bad_file_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{ not json ", encoding="utf-8")
            with self.assertRaises(ConfigError):
                loader._read_json(bad)

    def test_read_json_missing_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                loader._read_json(Path(tmp) / "nope.json")


if __name__ == "__main__":
    unittest.main()