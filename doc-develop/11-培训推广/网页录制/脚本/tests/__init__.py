# -*- coding: utf-8 -*-
"""测试包：确保 `import app` 在任意工作目录下可用。"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))