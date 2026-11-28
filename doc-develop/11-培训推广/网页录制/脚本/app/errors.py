# -*- coding: utf-8 -*-
"""失败分类与异常层次。

异常 -> 失败类别 -> 退出码的唯一映射收敛在 :func:`exit_code_for`。
"""
from __future__ import annotations

from enum import Enum
from pathlib import Path

from .exit_codes import ExitCode


class FailureKind(Enum):
    CONFIG = "config"                 # 配置错误：不重试
    ENV = "environment"               # 环境不可用：可重试
    PAGE_OR_DATA = "page_or_data"     # 页面/数据不符：有限重试
    ASSERTION = "assertion"           # 断言不成立：有限重试
    DIALOG = "dialog"                 # 对话框类型/文案不一致：有限重试
    MANUAL = "manual"                 # 需人工决策：不重试
    POSTPROCESS = "postprocess"       # 后处理失败：仅后处理重试 1 次
    INTERRUPTED = "interrupted"       # 用户中断


_KIND_EXIT = {
    FailureKind.CONFIG: ExitCode.CONFIG_ERROR,
    FailureKind.ENV: ExitCode.ENV_UNAVAILABLE,
    FailureKind.PAGE_OR_DATA: ExitCode.RECORD_FAILED,
    FailureKind.ASSERTION: ExitCode.RECORD_FAILED,
    FailureKind.DIALOG: ExitCode.RECORD_FAILED,
    FailureKind.MANUAL: ExitCode.RECORD_FAILED,
    FailureKind.POSTPROCESS: ExitCode.POSTPROCESS_FAILED,
    FailureKind.INTERRUPTED: ExitCode.INTERRUPTED,
}

_KIND_RETRYABLE = {
    FailureKind.CONFIG: False,
    FailureKind.ENV: True,
    FailureKind.PAGE_OR_DATA: True,
    FailureKind.ASSERTION: True,
    FailureKind.DIALOG: True,
    FailureKind.MANUAL: False,
    FailureKind.POSTPROCESS: True,
    FailureKind.INTERRUPTED: False,
}


class RecordingError(Exception):
    """录制相关异常基类，携带步骤号/选择器/现场证据/可重试标记。"""

    kind: FailureKind = FailureKind.PAGE_OR_DATA

    def __init__(
        self,
        message: str,
        *,
        step_index: int | None = None,
        selector: str | None = None,
        evidence: tuple[Path | str, ...] = (),
        retryable: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.step_index = step_index
        self.selector = selector
        self.evidence = tuple(Path(p) for p in evidence)
        self.retryable = _KIND_RETRYABLE[self.kind] if retryable is None else bool(retryable)

    @property
    def exit_code(self) -> ExitCode:
        return _KIND_EXIT[self.kind]

    def to_dict(self) -> dict:
        return {
            "kind": self.kind.value,
            "message": self.message,
            "stepIndex": self.step_index,
            "selector": self.selector,
            "evidence": [str(p) for p in self.evidence],
            "retryable": self.retryable,
            "exitCode": int(self.exit_code),
        }


class ConfigError(RecordingError):
    kind = FailureKind.CONFIG


class EnvironmentUnavailable(RecordingError):
    kind = FailureKind.ENV


class PageOrDataMismatch(RecordingError):
    kind = FailureKind.PAGE_OR_DATA


class AssertionFailed(RecordingError):
    kind = FailureKind.ASSERTION


class DialogMismatch(RecordingError):
    kind = FailureKind.DIALOG


class ManualInterventionRequired(RecordingError):
    kind = FailureKind.MANUAL


class PostProcessFailure(RecordingError):
    kind = FailureKind.POSTPROCESS


def exit_code_for(exc: BaseException) -> int:
    """异常 -> 退出码的唯一映射。"""
    if isinstance(exc, KeyboardInterrupt):
        return int(ExitCode.INTERRUPTED)
    if isinstance(exc, RecordingError):
        return int(exc.exit_code)
    return int(ExitCode.RECORD_FAILED)