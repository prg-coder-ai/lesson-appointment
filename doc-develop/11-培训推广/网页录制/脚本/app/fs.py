# -*- coding: utf-8 -*-
"""原子写入、原子改名与暂存工作区。

目标：任何中断都不产生"看似成品"的半个文件；旧文件在新文件成功落盘前保持不变。
"""
from __future__ import annotations

import json
import os
import tempfile
import uuid
from pathlib import Path

PART_SUFFIXES = (".part", ".tmp")


def _write_stream(fd: int, text: str, encoding: str) -> None:
    """把文本写入文件描述符并刷盘。单独成函数，便于测试注入失败。"""
    with os.fdopen(fd, "w", encoding=encoding, newline="") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())


def atomic_write_text(path: Path | str, text: str, encoding: str = "utf-8") -> Path:
    """原子写文本：先写同目录 .part 临时文件，再 os.replace 覆盖目标。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", suffix=".part", dir=str(target.parent))
    try:
        _write_stream(fd, text, encoding)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return target


def atomic_write_json(path: Path | str, obj, encoding: str = "utf-8") -> Path:
    """原子写 JSON（UTF-8、缩进 2、保留中文）。"""
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    return atomic_write_text(path, text + "\n", encoding=encoding)


def atomic_write_bytes(path: Path | str, data: bytes) -> Path:
    """原子写二进制。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", suffix=".part", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return target


def atomic_replace(src: Path | str, dst: Path | str) -> Path:
    """原子改名（跨目录同盘）。目标父目录不存在时自动创建。"""
    source, target = Path(src), Path(dst)
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(source, target)
    return target


def cleanup_partials(directory: Path | str) -> list[Path]:
    """清理目录内 .part/.tmp 残留，返回已删除文件列表。"""
    root = Path(directory)
    removed: list[Path] = []
    if not root.exists():
        return removed
    for item in root.rglob("*"):
        if item.is_file() and item.suffix in PART_SUFFIXES:
            try:
                item.unlink()
                removed.append(item)
            except OSError:
                pass
    return removed


class PendingWorkspace:
    """暂存工作区：录制与后处理先写此处，成功后再整体提交到产物目录。"""

    def __init__(self, root: Path | str, run_id: str | None = None) -> None:
        self.root = Path(root)
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.path = self.root / self.run_id
        self._committed = False

    def __enter__(self) -> "PendingWorkspace":
        self.path.mkdir(parents=True, exist_ok=True)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if not self._committed:
            self.discard()

    def file(self, name: str) -> Path:
        return self.path / name

    def commit(self, dst: Path | str) -> Path:
        """把工作区整体改名为最终目录。"""
        target = Path(dst)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(self.path, target)
        self._committed = True
        return target

    def discard(self) -> None:
        for item in sorted(self.path.rglob("*"), reverse=True):
            try:
                if item.is_file():
                    item.unlink()
                elif item.is_dir():
                    item.rmdir()
            except OSError:
                pass
        try:
            self.path.rmdir()
        except OSError:
            pass