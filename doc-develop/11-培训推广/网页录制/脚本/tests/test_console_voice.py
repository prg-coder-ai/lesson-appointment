# -*- coding: utf-8 -*-
"""旁白播放器的失败原因回传（不依赖音频设备，可在任意平台跑）。"""
import tempfile
import unittest
from pathlib import Path

from app import voice


class VoiceTest(unittest.TestCase):
    def test_missing_file_reports_reason(self):
        absent = Path(tempfile.gettempdir()) / "no-such-narration.wav"
        self.assertFalse(absent.exists())
        self.assertEqual(voice.play(absent), "")
        self.assertIn("不存在", voice.last_error())

    def test_empty_path_reports_config(self):
        self.assertEqual(voice.play(None), "")
        self.assertIn("未配置", voice.last_error())

    def test_stop_clears_current(self):
        voice.stop()
        self.assertEqual(voice.current(), "")


if __name__ == "__main__":
    unittest.main()
