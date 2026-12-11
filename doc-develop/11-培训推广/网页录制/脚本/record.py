# -*- coding: utf-8 -*-
"""薄入口：保留 run.bat 兼容，真实实现在 app.cli。

迁移说明（见技术设计 2.2.1）：
- record.py 收敛为 ≤60 行薄壳，from app.cli import main；
- 保留 Panel 导入别名一版，避免外部脚本引用断裂。
"""
from __future__ import annotations

import sys

from app.cli import main
from app.panel import Panel  # noqa: F401  兼容别名

__all__ = ["main", "Panel"]


if __name__ == "__main__":
    sys.exit(main())