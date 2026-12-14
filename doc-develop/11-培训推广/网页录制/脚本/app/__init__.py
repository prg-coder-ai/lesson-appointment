# -*- coding: utf-8 -*-
"""定制化自动录制应用包。

分层：入口(cli/panel) / 配置(settings specs config_loader validators)
/ 执行(action_executor actions timeline overlay_bridge) / 调度(scheduler state_store runlock)
/ 后处理(media qc artifacts) / 观测(runlog redactor)。
"""
from __future__ import annotations

__all__ = []
__version__ = "2.0.0"