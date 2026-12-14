# -*- coding: utf-8 -*-
import unittest
from dataclasses import replace

from app import config_loader as loader
from app import validators as v
from app.specs import FramePlan


def _codes(issues):
    return {i.code for i in issues}


class StaticValidatorTest(unittest.TestCase):
    def setUp(self):
        self.shot = loader.load_shot("E02_S01")
        self.env = loader.load_environment()
        self.roles = loader.load_roles()

    def test_valid_shot_has_no_error(self):
        issues = v.validate_shot(self.shot, env=self.env, roles=self.roles, pages=None, episode=None, audio_target=None)
        self.assertFalse(v.has_error(issues))

    def test_title_invalid(self):
        bad = replace(self.shot, title="长" * 50)
        issues = v.validate_shot(bad, env=self.env, roles=self.roles)
        self.assertIn("TITLE_INVALID", _codes(issues))

    def test_timeline_overrun(self):
        steps = list(self.shot.timeline)
        steps[-1] = replace(steps[-1], until=self.shot.target_seconds + 5.0)
        bad = replace(self.shot, timeline=tuple(steps))
        issues = v.validate_shot(bad, env=self.env, roles=self.roles)
        self.assertIn("TIMELINE_OVERRUN", _codes(issues))

    def test_action_not_registered(self):
        steps = list(self.shot.timeline)
        steps[0] = replace(steps[0], action="nope.action")
        bad = replace(self.shot, timeline=tuple(steps))
        issues = v.validate_shot(bad, env=self.env, roles=self.roles)
        self.assertIn("ACTION_NOT_REGISTERED", _codes(issues))

    def test_entry_not_found(self):
        bad = replace(self.shot, entry="does.not.exist")
        issues = v.validate_shot(bad, env=self.env, roles=self.roles)
        self.assertIn("ENTRY_NOT_FOUND", _codes(issues))

    def test_role_not_found(self):
        bad = replace(self.shot, roles=replace(self.shot.roles, main="nobody"))
        issues = v.validate_shot(bad, env=self.env, roles=self.roles)
        self.assertIn("ROLE_NOT_FOUND", _codes(issues))

    def test_frame_plan_invalid(self):
        bad = replace(self.shot, frames=FramePlan(count=9))
        issues = v.validate_shot(bad, env=self.env, roles=self.roles)
        self.assertIn("FRAME_PLAN_INVALID", _codes(issues))

    def test_selector_not_found_with_pages(self):
        pages = {"login": loader.load_page("login")} if (loader.settings.DIR_SELECTORS / "login.json").exists() else {}
        steps = list(self.shot.timeline)
        steps[0] = replace(steps[0], target="login.not_exist")
        bad = replace(self.shot, timeline=tuple(steps))
        if pages:
            issues = v.validate_shot(bad, env=self.env, roles=self.roles, pages=pages)
            self.assertIn("SELECTOR_NOT_FOUND", _codes(issues))

    def test_environment_video_params(self):
        bad_env = replace(self.env, video={"width": 1280, "height": 720, "fps": 30, "codec": "h264", "pixFmt": "yuv420p"})
        issues = v.validate_environment(bad_env)
        self.assertIn("ENV_VIDEO_PARAM_INVALID", _codes(issues))

    def test_environment_valid(self):
        issues = v.validate_environment(self.env)
        self.assertFalse([i for i in issues if i.severity == "error"])


if __name__ == "__main__":
    unittest.main()