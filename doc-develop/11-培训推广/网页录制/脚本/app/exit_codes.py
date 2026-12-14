# -*- coding: utf-8 -*-
"""六类进程退出码。"""
from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    """进程退出码：0 成功，其余为各类失败。"""

    SUCCESS = 0
    CONFIG_ERROR = 2
    ENV_UNAVAILABLE = 3
    RECORD_FAILED = 4
    POSTPROCESS_FAILED = 5
    BATCH_PARTIAL = 6
    INTERRUPTED = 130

    @classmethod
    def is_success(cls, code: int) -> bool:
        return int(code) == int(cls.SUCCESS)