# -*- coding: utf-8 -*-
import unittest

from app import config_loader as loader

TEACHER_SHOTS = {
    "E04_S01": 17.0,
    "E04_S02": 23.0,
    "E04_S09": 18.5,
    "E04_S10": 14.5,
}
ALLOWED_ACTIONS = {
    "hover",
    "click",
    "clickFirst",
    "waitVisible",
    "scrollTo",
    "selectOverlay",
    "hold",
    "waitUrl",
}
FORBIDDEN_SELECTOR_MARKS = (":nth-child", ":first-child", ":nth-of-type")


class TeacherShotConfigTest(unittest.TestCase):
    def test_shots_load_with_session(self):
        for shot, target in TEACHER_SHOTS.items():
            cfg = loader.load_raw_shot(shot)
            self.assertEqual(cfg["shot"], shot)
            self.assertEqual(cfg["session"], "teacher")
            self.assertEqual(cfg["entry"], "teacher.home")
            self.assertEqual(cfg["readySelector"], "#dynamic-content-center")
            self.assertAlmostEqual(float(cfg["targetSeconds"]), target, places=2)
            self.assertEqual(len(cfg["frameTimes"]), 3)
            self.assertTrue(cfg["timeline"])

    def test_timeline_monotonic_and_closes_at_target(self):
        for shot, target in TEACHER_SHOTS.items():
            cfg = loader.load_raw_shot(shot)
            previous = 0.0
            for item in cfg["timeline"]:
                self.assertGreaterEqual(float(item["at"]), previous, shot)
                self.assertGreaterEqual(float(item["until"]), float(item["at"]), shot)
                previous = float(item["until"])
            self.assertAlmostEqual(previous, target, places=2, msg=shot)

    def test_actions_declared(self):
        for shot, _target in TEACHER_SHOTS.items():
            cfg = loader.load_raw_shot(shot)
            for item in cfg["timeline"]:
                self.assertIn(item["action"], ALLOWED_ACTIONS, f"{shot} {item}")
                if item["action"] in {"hover", "click", "clickFirst", "waitVisible", "scrollTo", "selectOverlay"}:
                    self.assertTrue(item.get("selector"), f"{shot} {item.get('label')} 缺少 selector")
                    for mark in FORBIDDEN_SELECTOR_MARKS:
                        self.assertNotIn(mark, item["selector"], shot)

    def test_teacher_menu_keys_referenced(self):
        first = loader.load_raw_shot("E04_S01")
        keys = {item["selector"] for item in first["timeline"]}
        for key in ("today_course", "my_course", "booking_manage", "messages", "profile"):
            self.assertIn(f'div.menu-item[key="{key}"]', keys)


if __name__ == "__main__":
    unittest.main()