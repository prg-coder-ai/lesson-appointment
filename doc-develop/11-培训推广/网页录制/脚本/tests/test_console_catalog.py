# -*- coding: utf-8 -*-
"""控制台清单与详情（U21/U22 的验收点：角色归组、集内镜号、字幕偏移）。"""
import unittest

from app import config_loader
from app.console import catalog


class CatalogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.roles = config_loader.load_roles()
        cls.result = catalog.scan(cls.roles)

    def test_scan_counts_and_roles(self):
        shots = {e.shot: e for e in self.result.entries}
        # 61 = 分镜版 57 镜 + 4 个 LOGIN 会话镜
        self.assertEqual(len(shots), 61)
        self.assertEqual(self.result.errors, [])
        # 登录镜按 role 字段归组，业务镜按 session，guest:true 归游客
        self.assertEqual(shots["LOGIN_teacher"].role, "teacher")
        self.assertTrue(shots["LOGIN_teacher"].is_login)
        self.assertEqual(shots["E04_S01"].role, "teacher")
        self.assertFalse(shots["E04_S01"].is_login)
        self.assertEqual(shots["E05_S03"].role, "guest")
        self.assertEqual(shots["E02_S01"].role, "platform_admin")

    def test_per_role_lists(self):
        counts = {key: len(catalog.for_role(self.result, key)) for key in self.roles}
        self.assertEqual(counts["platform_admin"], 11)
        self.assertEqual(counts["tenant_admin"], 15)
        self.assertEqual(counts["teacher"], 12)
        self.assertEqual(counts["student"], 12)
        self.assertEqual(counts["guest"], 1)
        self.assertEqual(len(catalog.for_role(self.result, "shared")), 10)

    def test_all_storyboard_shots_registered(self):
        """分镜版 1-1 … 5-12 共 57 镜必须全部能扫到。"""
        expected = [f"E{ep:02d}_S{no:02d}" for ep, count in
                    ((1, 10), (2, 10), (3, 13), (4, 12), (5, 12)) for no in range(1, count + 1)]
        shots = {e.shot for e in self.result.entries if not e.is_login}
        self.assertEqual(len(shots), 57)
        self.assertEqual(sorted(shots), sorted(expected))

    def test_manual_shots_flagged_and_not_errors(self):
        manual = {e.shot: e for e in self.result.entries if e.is_manual}
        # 57 镜里 37 镜已有可执行动作表（11 + 3 试点 + 23 批量），余 20 镜（16 合成 + 4 跨端）
        self.assertEqual(len(manual), 20)
        self.assertEqual(manual["E01_S01"].role, "shared")
        self.assertEqual(manual["E01_S01"].record_mode, "composite")
        self.assertEqual(manual["E02_S09"].record_mode, "manual")
        self.assertEqual(manual["E04_S12"].record_mode, "composite")
        self.assertEqual(manual["E04_S12"].role, "teacher")
        self.assertTrue(all(e.error == "" for e in manual.values()))

    def test_manual_detail_shows_scene_and_narration(self):
        entry = next(e for e in self.result.entries if e.shot == "E02_S09")
        d = catalog.detail(entry, "https://demo.test/index.html", self.roles)
        self.assertTrue(d.scene)
        self.assertTrue(d.narration)
        self.assertEqual(d.record_mode, "manual")
        self.assertGreater(d.narration_seconds, 0)
        self.assertGreater(d.target_seconds, 0)
        self.assertGreater(len(d.srt_lines), 0)
        self.assertFalse(any("时间轴" in w for w in d.warnings))

    def test_login_entry_lookup(self):
        teacher = catalog.for_role(self.result, "teacher")
        self.assertEqual(catalog.login_entry(teacher, "teacher").shot, "LOGIN_teacher")
        self.assertIsNone(catalog.login_entry(teacher, "guest"))

    def test_uid_is_unique_and_ordered(self):
        uids = [e.uid for e in self.result.entries]
        self.assertEqual(len(uids), len(set(uids)))
        teacher = catalog.for_role(self.result, "teacher")
        # 登录优先，再按集号/镜号（人工镜与自动镜按镜号混排）
        self.assertEqual(teacher[0].shot, "LOGIN_teacher")
        self.assertEqual([e.shot for e in teacher[1:]],
                         [f"E04_S{i:02d}" for i in range(1, 11)] + ["E04_S12"])

    def test_detail_episode4_uses_manifest_keys(self):
        entry = next(e for e in self.result.entries if e.shot == "E04_S01")
        d = catalog.detail(entry, "https://demo.test/index.html", self.roles)
        self.assertEqual(d.target_seconds, 17.0)
        self.assertEqual(d.audio_seconds, 8.23)
        self.assertEqual(d.delay_seconds, 17.0)
        self.assertEqual(d.char_count, 42)
        self.assertEqual(d.shot_no, "4-1")
        # 第 4 集入点是全集绝对时间，偏移必须是该集首镜入点 600s
        self.assertAlmostEqual(d.srt_offset, 600.0, places=3)
        self.assertEqual(len(d.srt_lines), 3)
        self.assertTrue(all(m.exists for m in d.media))

    def test_detail_episode2_offset(self):
        entry = next(e for e in self.result.entries if e.shot == "E02_S01")
        d = catalog.detail(entry, "https://demo.test/index.html", self.roles)
        self.assertAlmostEqual(d.srt_offset, 150.0, places=3)
        self.assertEqual(len(d.srt_lines), 3)

    def test_detail_login_shot_has_no_episode(self):
        entry = next(e for e in self.result.entries if e.shot == "LOGIN_teacher")
        d = catalog.detail(entry, "https://demo.test/index.html", self.roles)
        self.assertIsNone(d.srt_from)
        self.assertTrue(any("字幕" in w or "配音" in w for w in d.warnings))

    def test_srt_time_tolerant_to_single_digit(self):
        self.assertAlmostEqual(catalog._parse_srt_seconds("00:2:30.000"), 150.0, places=3)
        self.assertAlmostEqual(catalog._parse_srt_seconds("00:0:00.200"), 0.2, places=3)

    def test_range_text_public(self):
        self.assertEqual(catalog.hms(600.0), "00:10:00,000")


if __name__ == "__main__":
    unittest.main()

