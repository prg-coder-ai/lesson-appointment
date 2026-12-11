# -*- coding: utf-8 -*-
"""前置检查分支、事件桥、日志补注（U24/U36/U39 的验收点，不启动浏览器）。"""
import json
import queue
import tempfile
import unittest
from pathlib import Path

from app import config_loader
from app.console import catalog
from app.console.models import (
    CredentialState,
    FailStage,
    ShotEntry,
    ShotKind,
    ShotStatus,
    TEXT,
    fail_text,
    mask_account,
)
from app.console.worker import ConsoleSink, Worker, _annotate_log


class ModelsTest(unittest.TestCase):
    def test_entry_uid_unique_when_shot_repeats(self):
        paths = [Path("a.json"), Path("b.json")]
        entries = [ShotEntry("E04_S01", "t", "teacher", ShotKind.BUSINESS, 4, 17.0, i, p)
                   for i, p in enumerate(paths, 1)]
        self.assertEqual([e.uid for e in entries], ["E04_S01#1", "E04_S01#2"])

    def test_fail_text_is_closed_set(self):
        self.assertEqual(fail_text(FailStage.PRECHECK), "失败（前置不通过）")
        self.assertEqual(fail_text(FailStage.INJECT), "失败（注入失败）")
        self.assertEqual(fail_text(FailStage.RECORD), "失败（录制失败）")
        self.assertEqual(fail_text(FailStage.POST), "失败（后处理失败）")

    def test_mask_account(self):
        self.assertEqual(mask_account(""), "")
        self.assertEqual(mask_account("ab"), "**")
        self.assertEqual(mask_account("13800001234"), "1***4")

    def test_status_values(self):
        self.assertEqual(
            [s.value for s in ShotStatus],
            ["未录制", "录制中", "通过", "失败", "跳过", "已取消", "已演练"],
        )


class ConsoleSinkTest(unittest.TestCase):
    def test_step_and_done_become_events(self):
        q: queue.Queue = queue.Queue()
        sink = ConsoleSink(q, "E04_S01")
        sink.post("begin")
        sink.post("step", text="输入账号")
        sink.post("done", result={"ok": True, "video": "v.mp4", "log": "l.json"})
        events = [q.get_nowait() for _ in range(3)]
        self.assertEqual([e["kind"] for e in events], ["stage", "stage", "kernel_done"])
        self.assertEqual(events[1]["text"], "输入账号")
        self.assertGreaterEqual(events[1]["elapsed"], 0.0)
        self.assertTrue(events[2]["result"]["ok"])


class LogAnnotateTest(unittest.TestCase):
    def test_annotate_writes_stage_and_inject_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "E04_S01.json"
            path.write_text(json.dumps({"shot": "E04_S01", "ok": False}, ensure_ascii=False),
                            encoding="utf-8")
            _annotate_log(str(path), FailStage.POST, "超差", "inject.json")
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["failStage"], "后处理")
            self.assertEqual(data["failReason"], "超差")
            self.assertEqual(data["injectRef"], "inject.json")
            self.assertTrue(data["injected"])

    def test_annotate_ignores_missing_or_placeholder_log(self):
        _annotate_log("-", FailStage.RECORD, "x", None)      # 登录镜 log 占位符
        _annotate_log("", FailStage.RECORD, "x", None)
        _annotate_log("Z:/not-exists.json", FailStage.RECORD, "x", None)


class PrecheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.roles = config_loader.load_roles()
        cls.result = catalog.scan(cls.roles)
        cls.worker = Worker(queue.Queue())

    @classmethod
    def tearDownClass(cls):
        cls.worker.shutdown()

    def _entry(self, shot: str):
        return next(e for e in self.result.entries if e.shot == shot)

    def test_url_branch(self):
        code, msg = self.worker._precheck(
            self._entry("E04_S01"), CredentialState("teacher", ""), self.roles["teacher"])
        self.assertEqual((code, msg), ("URL", TEXT["ERR_URL"]))

    def test_account_and_password_branch(self):
        url = "https://demo.test/index.html"
        code, msg = self.worker._precheck(
            self._entry("E04_S01"),
            CredentialState("teacher", url=url, account="", password="p", tenant_code="demo"),
            self.roles["teacher"])
        self.assertEqual((code, msg), ("ACCOUNT", TEXT["ERR_ACCOUNT"]))
        code, msg = self.worker._precheck(
            self._entry("E04_S01"),
            CredentialState("teacher", url=url, account="t1", password="", tenant_code="demo"),
            self.roles["teacher"])
        self.assertEqual((code, msg), ("PASSWORD", TEXT["ERR_PASSWORD"]))

    def test_tenant_branch_when_profile_requires_input(self):
        profile = self.roles["teacher"]
        self.assertEqual((profile.tenant_code or {}).get("mode"), "input")
        code, msg = self.worker._precheck(
            self._entry("E04_S01"),
            CredentialState("teacher", url="https://demo.test/index.html", account="t1", password="p"),
            profile)
        self.assertEqual((code, msg), ("TENANT", TEXT["ERR_TENANT_REQUIRED"]))

    def test_guest_skips_credentials(self):
        profile = self.roles["guest"]
        self.assertIsNone(
            self.worker._precheck(self._entry("E05_S03"),
                                  CredentialState("guest", url="https://demo.test/index.html"), profile))

    def test_manual_shot_blocked_before_credentials(self):
        entry = self._entry("E02_S09")
        self.assertTrue(entry.is_manual)
        code, msg = self.worker._precheck(
            entry, CredentialState("platform_admin", "https://demo.test/index.html"),
            self.roles["platform_admin"])
        self.assertEqual(code, "MANUAL")
        self.assertIn("人工", msg)

    def test_business_shot_without_session_is_not_blocked(self):
        """按“操作者已登录”约定：缺会话文件不再挡录制，只提示手动登录。"""
        entry = self._entry("E02_S02")
        self.assertIsNone(self.worker._precheck(
            entry,
            CredentialState("platform_admin", "https://demo.test/index.html",
                            account="a", password="p"),
            self.roles["platform_admin"]))

    def test_login_shot_precheck_ignores_missing_narration(self):
        """登录镜按设计无旁白 wav，不能因此被“素材缺失”挡住。"""
        entry = self._entry("LOGIN_teacher")
        self.assertIsNone(self.worker._precheck(
            entry,
            CredentialState("teacher", "https://demo.test/index.html",
                            account="t1", password="p", tenant_code="demo"),
            self.roles["teacher"]))

    def test_shared_manual_record_one_fails_without_keyerror(self):
        entry = next(e for e in self.result.entries if e.shot == "E01_S01")
        q: queue.Queue = queue.Queue()
        worker = Worker(q)
        try:
            runtime = worker._record_one(entry, CredentialState("shared", url="https://demo.test/"), None)
            self.assertEqual(runtime.status, ShotStatus.FAILED)
            self.assertEqual(runtime.fail_stage, FailStage.PRECHECK)
        finally:
            worker.shutdown()

    def test_error_texts_are_registry_values(self):
        for key in ("ERR_NO_SESSION", "ERR_NO_MEDIA", "ERR_DIR", "ERR_TIMELINE",
                    "ERR_MANUAL", "GROUP_ONLY_MANUAL", "STATUS_SKIP_MANUAL"):
            self.assertTrue(TEXT[key].strip())


if __name__ == "__main__":
    unittest.main()
