# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from app import settings


class SettingsTest(unittest.TestCase):
    def test_base_dir_name(self):
        self.assertEqual(settings.BASE_DIR.name, "脚本")
        self.assertEqual(settings.SHOT_ROOT, settings.BASE_DIR.parent)

    def test_record_size_even(self):
        self.assertEqual(settings.record_size({"browser": (0, 0, 1920, 1080)}), (1920, 1080))
        w, h = settings.record_size({"browser": (0, 0, 1921, 1081)})
        self.assertEqual(w % 2, 0)
        self.assertEqual(h % 2, 0)

    def test_pick_screens_shape(self):
        screens = settings.pick_screens()
        self.assertIn("monitors", screens)
        self.assertIn("prompt", screens)
        self.assertIn("browser", screens)

    def test_load_save_local_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = settings.LOCAL_CONF
            settings.LOCAL_CONF = Path(tmp) / "config.local.json"
            try:
                self.assertEqual(settings.load_local(), {})
                settings.save_local({"url": "http://x", "account": "a@b", "password": "secret"})
                data = settings.load_local()
                self.assertEqual(data, {"url": "http://x", "account": "a@b"})
            finally:
                settings.LOCAL_CONF = original


if __name__ == "__main__":
    unittest.main()