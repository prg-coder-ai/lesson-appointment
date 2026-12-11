# -*- coding: utf-8 -*-
"""人工镜旁白提词：时间点换算与无字幕时的兜底拆分。"""
import unittest

from app.console.worker import build_manual_cues


class ManualCuesTest(unittest.TestCase):
    def test_srt_lines_are_converted_to_shot_relative_time(self):
        srt = [(600.0, 602.0, "第一句"), (603.0, 605.0, "第二句"), (700.0, 702.0, "别的镜")]
        cues = build_manual_cues("", srt, base=600.0, narration_seconds=6.0, target=12.0)
        self.assertEqual([t for t, _ in cues], [0.0, 3.0, 10.0][:2])
        self.assertEqual([x for _, x in cues], ["第一句", "第二句"])

    def test_fallback_splits_sentences_by_length(self):
        text = "先看左侧菜单。再点开课程列表！最后检查状态。"
        cues = build_manual_cues(text, [], base=0.0, narration_seconds=9.0, target=12.0)
        self.assertEqual(len(cues), 3)
        self.assertEqual(cues[0], (0.0, "先看左侧菜单。"))
        times = [t for t, _ in cues]
        self.assertEqual(times, sorted(times))
        self.assertTrue(all(t < 12.0 for t in times))

    def test_empty_narration_has_no_cues(self):
        self.assertEqual(build_manual_cues("", [], 0.0, 0.0, 12.0), [])

    def test_narration_wins_over_srt_fragments(self):
        srt = [(0.0, 1.0, "半句、"), (4.0, 5.0, "另半句，")]
        cues = build_manual_cues("先打开菜单。再点课程。", srt, 0.0, 6.0, 10.0)
        self.assertEqual([x for _, x in cues], ["先打开菜单。", "再点课程。"])

    def test_cue_beyond_target_is_dropped(self):
        srt = [(0.0, 1.0, "A"), (20.0, 21.0, "B")]
        cues = build_manual_cues("", srt, base=0.0, narration_seconds=10.0, target=12.0)
        self.assertEqual([x for _, x in cues], ["A"])


if __name__ == "__main__":
    unittest.main()
