# -*- coding: utf-8 -*-
import unittest

from app import config_loader as loader

STUDENT_SHOTS = {
    "E05_S03": 22.0,
    "E05_S04": 27.5,
    "E05_S05": 27.5,
    "E05_S08": 24.5,
    "E05_S10": 18.0,
    "E05_S11": 21.0,
}
GUEST_SHOTS = {"E05_S03"}
ALLOWED_ACTIONS = {
    "hover",
    "click",
    "clickFirst",
    "waitVisible",
    "scrollTo",
    "selectOverlay",
    "type",
    "hold",
}
FORBIDDEN_SELECTOR_MARKS = (":nth-child", ":first-child", ":nth-of-type")


class StudentShotConfigTest(unittest.TestCase):
    def test_shots_load_with_session(self):
        for shot, target in STUDENT_SHOTS.items():
            cfg = loader.load_raw_shot(shot)
            self.assertEqual(cfg["shot"], shot)
            if shot in GUEST_SHOTS:
                self.assertNotIn("session", cfg)
                self.assertNotIn("entry", cfg)
            else:
                self.assertEqual(cfg["session"], "student")
                self.assertEqual(cfg["entry"], "student.home")
                self.assertEqual(cfg["readySelector"], "#dynamic-content-center")
            self.assertAlmostEqual(float(cfg["targetSeconds"]), target, places=2)
            self.assertEqual(len(cfg["frameTimes"]), 3)

    def test_timeline_monotonic_and_closes_at_target(self):
        for shot, target in STUDENT_SHOTS.items():
            cfg = loader.load_raw_shot(shot)
            previous = 0.0
            for item in cfg["timeline"]:
                self.assertGreaterEqual(float(item["at"]), previous, shot)
                self.assertGreaterEqual(float(item["until"]), float(item["at"]), shot)
                previous = float(item["until"])
            self.assertAlmostEqual(previous, target, places=2, msg=shot)

    def test_actions_and_selectors_declared(self):
        for shot, _target in STUDENT_SHOTS.items():
            cfg = loader.load_raw_shot(shot)
            for item in cfg["timeline"]:
                self.assertIn(item["action"], ALLOWED_ACTIONS, f"{shot} {item}")
                self.assertTrue(item.get("selector"), f"{shot} {item.get('label')} 缺少 selector")
                for mark in FORBIDDEN_SELECTOR_MARKS:
                    self.assertNotIn(mark, item["selector"], shot)

    def test_schedule_preview_shot_covers_promise(self):
        cfg = loader.load_raw_shot("E05_S05")
        selectors = {item["selector"] for item in cfg["timeline"]}
        for expected in (
            "#scheduleSelect",
            "#btn-toggle-history",
            "#previewBtn",
            "#originalTimeZone",
            "#quotaText",
            '.result-tab[data-tab="calendar"]',
        ):
            self.assertIn(expected, selectors)


if __name__ == "__main__":
    unittest.main()