# -*- coding: utf-8 -*-
import os
import tempfile
import threading
import unittest
from pathlib import Path

import app.fs as fs


class FsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_atomic_write_text_and_json(self):
        target = self.dir / "sub" / "a.txt"
        fs.atomic_write_text(target, "hello")
        self.assertEqual(target.read_text(encoding="utf-8"), "hello")
        jtarget = self.dir / "b.json"
        fs.atomic_write_json(jtarget, {"k": "中文"})
        self.assertIn("中文", jtarget.read_text(encoding="utf-8"))
        self.assertEqual(fs.cleanup_partials(self.dir), [])

    def test_atomic_write_failure_keeps_old_file(self):
        target = self.dir / "keep.txt"
        fs.atomic_write_text(target, "old")
        original = fs._write_stream

        def boom(fd, text, encoding):
            os.close(fd)
            raise RuntimeError("injected")

        fs._write_stream = boom
        try:
            with self.assertRaises(RuntimeError):
                fs.atomic_write_text(target, "new")
        finally:
            fs._write_stream = original
        self.assertEqual(target.read_text(encoding="utf-8"), "old")
        self.assertEqual(list(self.dir.glob("*.part")), [])

    def test_concurrent_write_no_half_file(self):
        target = self.dir / "c.txt"
        fs.atomic_write_text(target, "start")
        payloads = ["A" * 50000, "B" * 50000]

        def writer(text):
            for _ in range(5):
                fs.atomic_write_text(target, text)

        threads = [threading.Thread(target=writer, args=(p,)) for p in payloads]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        content = target.read_text(encoding="utf-8")
        self.assertIn(content, payloads)

    def test_pending_workspace_commit_and_discard(self):
        root = self.dir / "pending"
        with fs.PendingWorkspace(root) as ws:
            fs.atomic_write_text(ws.file("x.txt"), "y")
            final = ws.commit(self.dir / "final")
        self.assertTrue((final / "x.txt").exists())

        with fs.PendingWorkspace(root) as ws2:
            fs.atomic_write_text(ws2.file("z.txt"), "z")
        self.assertFalse(ws2.path.exists())


if __name__ == "__main__":
    unittest.main()