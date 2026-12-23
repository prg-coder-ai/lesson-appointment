# -*- coding: utf-8 -*-
import unittest

from app import config_loader as loader
from app import legacy_runner as runner


class RoleLoginConfigTest(unittest.TestCase):
    def test_four_role_shots_registered(self):
        roles = loader.load_roles()
        for role in runner.ROLE_ORDER:
            self.assertIn(role, roles)
            cfg = loader.load_raw_shot(runner.ROLE_CONFIG[role])
            self.assertEqual(cfg["role"], role)
            self.assertEqual(cfg["shot"], runner.ROLE_CONFIG[role])
            self.assertGreaterEqual(float(cfg["targetSeconds"]), 12.0)
            self.assertEqual(len(cfg["frameTimes"]), 3)
            self.assertTrue(cfg["timeline"])
            last = cfg["timeline"][-1]
            self.assertEqual(last["action"], "waitUrl")
            self.assertEqual(last["until"], cfg["targetSeconds"])
            pattern = roles[role].landing["pattern"]
            self.assertEqual(last["pattern"], pattern)

    def test_timeline_nodes_monotonic(self):
        for role in runner.ROLE_ORDER:
            cfg = loader.load_raw_shot(runner.ROLE_CONFIG[role])
            previous = 0.0
            for item in cfg["timeline"]:
                self.assertGreaterEqual(float(item["at"]), previous)
                self.assertGreaterEqual(float(item["until"]), float(item["at"]))
                previous = float(item["until"])

    def test_platform_admin_keeps_readonly_linkage(self):
        cfg = loader.load_raw_shot(runner.ROLE_CONFIG["platform_admin"])
        readonly = [item for item in cfg["timeline"] if item["action"] == "assertReadonly"]
        self.assertEqual(len(readonly), 1)
        self.assertEqual(readonly[0]["expect"], "platform")
        self.assertFalse(runner.needs_tenant_code(cfg))

    def test_tenant_roles_input_tenant_code(self):
        for role in ("tenant_admin", "teacher", "student"):
            cfg = loader.load_raw_shot(runner.ROLE_CONFIG[role])
            self.assertTrue(runner.needs_tenant_code(cfg))
            self.assertFalse(any(item["action"] == "assertReadonly" for item in cfg["timeline"]))
            tenant_steps = [
                item for item in cfg["timeline"]
                if item["action"] == "type" and item.get("from") == "tenantCode"
            ]
            self.assertEqual(len(tenant_steps), 1)
            self.assertEqual(tenant_steps[0]["selector"], "#login-tenant-code")

    def test_role_targets_follow_audio(self):
        self.assertAlmostEqual(float(loader.load_raw_shot(runner.ROLE_CONFIG["platform_admin"])["targetSeconds"]), 14.5, places=2)
        self.assertAlmostEqual(float(loader.load_raw_shot(runner.ROLE_CONFIG["tenant_admin"])["targetSeconds"]), 14.0, places=2)


class RoleArgsTest(unittest.TestCase):
    def test_expand_roles_all_keeps_order(self):
        self.assertEqual(runner.expand_roles("all"), list(runner.ROLE_ORDER))

    def test_expand_roles_dedup_and_alias(self):
        self.assertEqual(runner.expand_roles("管理员,teacher"), ["tenant_admin", "teacher"])
        self.assertEqual(runner.expand_roles("教师,teacher"), ["teacher"])

    def test_unknown_role_rejected(self):
        with self.assertRaises(ValueError):
            runner.normalize_role("guest")

    def test_resolve_roles_from_args(self):
        args = runner.parse_args(["--role", "student"])
        self.assertEqual(runner.resolve_roles(args), ["student"])
        args = runner.parse_args(["--roles", "平台管理员,学生"])
        self.assertEqual(runner.resolve_roles(args), ["platform_admin", "student"])
        args = runner.parse_args([])
        self.assertEqual(runner.resolve_roles(args), [])

    def test_parse_tenant_code_arg(self):
        args = runner.parse_args(["--role", "student", "--tenant-code", "demo01"])
        self.assertEqual(args.tenant_code, "demo01")


if __name__ == "__main__":
    unittest.main()