# -*- coding: utf-8 -*-
"""注入模板静态校验与请求体构造（U37/U38 的验收点，不启动浏览器）。"""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from app import config_loader, settings
from app.console import inject


class InjectTemplateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.roles = config_loader.load_roles()

    def test_builtin_templates_valid(self):
        valid, bad = inject.load_templates(self.roles)
        self.assertEqual(bad, [])
        names = sorted(t.name for t in valid)
        self.assertEqual(names, ["排期创建", "预约创建"])
        by_role = {t.role: t for t in valid}
        self.assertIn("tenant_admin", by_role)
        self.assertIn("student", by_role)
        # 只允许既有 REST 接口，path 不得带主机
        for t in valid:
            self.assertTrue(t.path.startswith("/"))
            self.assertIn(t.method, {"POST", "PUT", "PATCH", "DELETE"})

    def test_templates_for_filters_by_role(self):
        valid, _ = inject.load_templates(self.roles)
        self.assertEqual([t.name for t in inject.templates_for(valid, "student")], ["预约创建"])
        self.assertEqual(inject.templates_for(valid, "teacher"), [])

    def test_reject_credential_field_in_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text(json.dumps({
                "name": "非法模板", "role": "student", "method": "POST", "path": "/x",
                "body": {"password": "123"},
                "params": [{"name": "a", "label": "A"}],
            }, ensure_ascii=False), encoding="utf-8")
            self.assertIn("凭证", inject.validate_file(path, self.roles))

    def test_reject_param_without_declaration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad2.json"
            path.write_text(json.dumps({
                "name": "非法模板2", "role": "student", "method": "POST", "path": "/x",
                "body": {"scheduleId": {"$param": "missing"}},
                "params": [{"name": "a", "label": "A"}],
            }, ensure_ascii=False), encoding="utf-8")
            self.assertIn("未声明", inject.validate_file(path, self.roles))

    def test_reject_duplicate_name_and_unknown_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.json"
            path.write_text(json.dumps({
                "name": "排期创建", "role": "student", "method": "POST", "path": "/x",
                "body": {}, "params": [{"name": "a", "label": "A"}],
            }, ensure_ascii=False), encoding="utf-8")
            seen = {"排期创建": "排期创建.json"}
            self.assertIn("重复", inject.validate_file(path, self.roles, seen))

            path.write_text(json.dumps({
                "name": "另一个", "role": "ghost_role", "method": "POST", "path": "/x",
                "body": {}, "params": [{"name": "a", "label": "A"}],
            }, ensure_ascii=False), encoding="utf-8")
            self.assertIn("未登记", inject.validate_file(path, self.roles, {}))

    def test_build_body_coerces_number_and_reuses_param(self):
        valid, _ = inject.load_templates(self.roles)
        schedule = next(t for t in valid if t.role == "tenant_admin")
        body = inject.build_body(schedule, {
            "courseId": "C0001", "startDate": "2026-12-01", "startTime": "10:00",
            "endTime": "11:00", "classDuration": "60", "repeatType": "0", "name": "演示排期",
        })
        self.assertEqual(body["classDuration"], 60)
        self.assertIsInstance(body["classDuration"], int)
        self.assertEqual(body["repeatType"], 0)
        self.assertEqual(body["endDate"], "2026-12-01")   # 同一参数复用
        self.assertEqual(body["status"], "active")

    def test_missing_required_reports_labels(self):
        valid, _ = inject.load_templates(self.roles)
        booking = next(t for t in valid if t.role == "student")
        self.assertEqual(
            inject.missing_required(booking, {"scheduleId": "S1", "status": "booked"}),
            ["教师 ID"],
        )
        self.assertEqual(inject.missing_required(booking, {}), ["排期 ID", "教师 ID", "预约状态"])

    def test_mask_values_hides_credentials(self):
        masked = inject.mask_values({"scheduleId": "SCHEDULE-0001", "password": "p"})
        self.assertEqual(masked["password"], "***")
        self.assertEqual(masked["scheduleId"], "SC***01")

    def test_judge_success_code(self):
        valid, _ = inject.load_templates(self.roles)
        booking = next(t for t in valid if t.role == "student")
        ok, code, rows = inject.judge(booking, {"status": 200, "text": '{"code":200,"data":"B1"}'})
        self.assertTrue(ok)
        self.assertEqual(code, "200")
        self.assertEqual(rows, inject._NOT_COUNTED)
        ok2, _, _ = inject.judge(booking, {"status": 200, "text": '{"code":400}'})
        self.assertFalse(ok2)

    def test_load_templates_reads_dir_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = settings.DIR_INJECT
            settings.DIR_INJECT = Path(tmp)
            try:
                path = Path(tmp) / "x.json"
                path.write_text(json.dumps({
                    "name": "临时", "role": "student", "method": "POST", "path": "/x",
                    "body": {}, "params": [{"name": "a", "label": "A"}],
                }, ensure_ascii=False), encoding="utf-8")
                valid, bad = inject.load_templates(self.roles)
                self.assertEqual([t.name for t in valid], ["临时"])
                self.assertEqual(bad, [])
            finally:
                settings.DIR_INJECT = original


if __name__ == "__main__":
    unittest.main()
