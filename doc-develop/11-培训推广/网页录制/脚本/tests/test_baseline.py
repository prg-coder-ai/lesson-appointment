# -*- coding: utf-8 -*-
"""基线：冻结 E02_S01 旧表与归一结果，后续批次不得破坏。"""
import unittest

from app import config_loader as loader
from app import settings


class BaselineTest(unittest.TestCase):
    def test_legacy_file_bytes_frozen(self):
        action_path = settings.DIR_ACTION / "E02_S01.json"
        fixture = settings.DIR_TESTS / "fixtures" / "E02_S01.legacy.json"
        self.assertTrue(fixture.exists(), "缺少基线夹具 fixtures/E02_S01.legacy.json")
        self.assertEqual(action_path.read_bytes(), fixture.read_bytes())

    def test_normalized_snapshot(self):
        raw = loader.load_raw_shot("E02_S01")
        norm, _ = loader.normalize_legacy(raw, "E02_S01")
        snapshot = {
            "episode": norm["episode"],
            "level": norm["level"],
            "entry": norm["entry"],
            "roleMain": norm["roles"]["main"],
            "actions": [s["action"] for s in norm["timeline"]],
            "assertionTypes": [a["type"] for a in norm["assertions"]],
        }
        expected = {
            "episode": 2,
            "level": "A",
            "entry": "login",
            "roleMain": "platform_admin",
            "actions": [
                "input.typeText",
                "input.typeText",
                "select.option",
                "assert.attribute",
                "pointer.hover",
                "pointer.click",
                "wait.url",
            ],
            "assertionTypes": ["attribute"],
        }
        self.assertEqual(snapshot, expected)


if __name__ == "__main__":
    unittest.main()