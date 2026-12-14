# -*- coding: utf-8 -*-
import json
import unittest

from app import config_loader as loader
from app import settings


class LegacyNormalizeTest(unittest.TestCase):
    def test_e02s01_step_mapping(self):
        raw = loader.load_raw_shot("E02_S01")
        norm, warnings = loader.normalize_legacy(raw, "E02_S01")
        self.assertEqual(norm["episode"], 2)
        self.assertEqual(norm["level"], "A")
        self.assertEqual(norm["entry"], "login")
        self.assertEqual(norm["roles"]["main"], "platform_admin")
        self.assertEqual(len(norm["timeline"]), 7)
        self.assertEqual(norm["timeline"][0]["action"], "input.typeText")
        self.assertEqual(norm["timeline"][0]["target"], "#username")
        self.assertEqual(norm["timeline"][0]["params"]["from"], "credential.account")
        self.assertEqual(norm["timeline"][1]["action"], "input.typeText")
        self.assertEqual(norm["timeline"][2]["action"], "select.option")
        self.assertEqual(norm["timeline"][2]["params"]["value"], "platform_admin")
        self.assertEqual(norm["timeline"][3]["action"], "assert.attribute")
        self.assertEqual(norm["timeline"][4]["action"], "pointer.hover")
        self.assertEqual(norm["timeline"][5]["action"], "pointer.click")
        self.assertEqual(norm["timeline"][6]["action"], "wait.url")
        self.assertEqual(len(norm["assertions"]), 1)
        self.assertEqual(norm["assertions"][0]["type"], "attribute")
        self.assertEqual(norm["assertions"][0]["expect"]["value"], "platform")

    def test_end_action_dropped_with_warning(self):
        raw = {
            "shot": "E99_S99",
            "title": "t",
            "targetSeconds": 5.0,
            "timeline": [
                {"at": 0.0, "until": 1.0, "action": "hold", "duration": 1.0, "label": "停留"},
                {"at": 1.0, "action": "end", "label": "结束"},
            ],
        }
        norm, warnings = loader.normalize_legacy(raw, "E99_S99")
        self.assertEqual(len(norm["timeline"]), 1)
        self.assertEqual(norm["timeline"][0]["action"], "wait.duration")
        self.assertTrue(any("LEGACY_END_IGNORED" in w for w in warnings))

    def test_disk_file_not_modified(self):
        action_path = settings.DIR_ACTION / "E02_S01.json"
        fixture = settings.DIR_TESTS / "fixtures" / "E02_S01.legacy.json"
        self.assertEqual(action_path.read_bytes(), fixture.read_bytes())


if __name__ == "__main__":
    unittest.main()