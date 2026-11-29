# -*- coding: utf-8 -*-
"""登录口径：动作表按角色子目录解析、登录类型不录制、S01 登录界面仍可录。"""
import unittest
from queue import Queue
from threading import Event

from app import config_loader
from app.console import catalog, models
from app.console.models import CredentialState, ShotStatus
from app.console.worker import Worker


class ActionPathPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.roles = config_loader.load_roles()
        cls.result = catalog.scan(cls.roles)

    def test_role_subdir_actions_resolve(self):
        """E03_* 放在 actions/tenant 下，必须能被 load_raw_shot 找到。"""
        raw = config_loader.load_raw_shot("E03_S02")
        self.assertEqual(raw["shot"], "E03_S02")
        raw = config_loader.load_raw_shot("E05_S06")
        self.assertEqual(raw["shot"], "E05_S06")

    def test_every_auto_shot_has_readable_actions(self):
        for entry in self.result.entries:
            if entry.is_manual:
                continue
            raw = config_loader.load_raw_shot(entry.shot)
            self.assertEqual(raw["shot"], entry.shot)
            self.assertTrue(raw.get("timeline"), entry.shot)

    def test_login_entries_are_the_only_login_type(self):
        login = [e.shot for e in self.result.entries if e.is_login]
        self.assertEqual(sorted(login), sorted([
            "LOGIN_platform_admin", "LOGIN_tenant_admin",
            "LOGIN_teacher", "LOGIN_student",
        ]))
        # 各组 S01 的登录界面镜头不属于登录类型，必须仍可录（E01_S01 是片头合成镜）
        for shot in ("E02_S01", "E03_S01", "E05_S01"):
            entry = next(e for e in self.result.entries if e.shot == shot)
            self.assertFalse(entry.is_login, shot)
            self.assertEqual(entry.record_mode, "auto", shot)

    def test_texts_for_new_policy(self):
        self.assertIn("登录类型不录制", models.TEXT["ERR_LOGIN_NOT_RECORDED"])
        self.assertEqual(models.TEXT["STATUS_SKIP_LOGIN"], "跳过（登录类型）")


class WorkerLoginPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.roles = config_loader.load_roles()
        cls.result = catalog.scan(cls.roles)
        cls.worker = Worker.__new__(Worker)
        cls.worker.q = Queue()
        cls.worker._roles = cls.roles
        cls.worker.stop_event = Event()

    def _entry(self, shot):
        return next(e for e in self.result.entries if e.shot == shot)

    def test_login_entries_do_not_form_a_group(self):
        login = [self._entry(s) for s in ("LOGIN_teacher", "LOGIN_tenant_admin")]
        self.assertFalse(self.worker._live_enabled(login))
        business = [self._entry("E03_S01"), self._entry("E03_S02")]
        self.assertTrue(self.worker._live_enabled(business))

    def test_single_login_entry_is_refused(self):
        entry = self._entry("LOGIN_tenant_admin")
        cred = CredentialState(role="tenant_admin", url="https://152.136.254.127",
                               account="demo", password="x", tenant_code="demo")
        runtime = self.worker._record_one(entry, cred, None)
        self.assertIs(runtime.status, ShotStatus.FAILED)
        self.assertIn("登录类型不录制", runtime.reason or "")


class TeacherInfoShotTest(unittest.TestCase):
    def test_enters_edit_from_view_mode(self):
        """#btns-edit 初始 display:none，必须先点查看模式的「编辑」再等它出现。"""
        raw = config_loader.load_raw_shot("E04_S11")
        views = [s for s in raw["timeline"]
                 if s.get("action") == "waitVisible" and s.get("selector") == "#btns-view"]
        self.assertTrue(views, "必须先等 #btns-view 出现在查看模式")
        self.assertTrue(any(step.get("text") == "编辑" for step in raw["timeline"]))
        self.assertTrue(any(step.get("text") == "取消" for step in raw["timeline"]))


if __name__ == "__main__":
    unittest.main()
