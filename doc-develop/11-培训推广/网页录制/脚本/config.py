# -*- coding: utf-8 -*-
"""兼容层：保留原 config.py 公开名称，内部委托 app.settings / app.config_loader。

外部脚本仍可 `import config` 并访问下列名称。
"""
from __future__ import annotations

from app import settings as _settings
from app.config_loader import load_raw_shot as _load_raw_shot

BASE_DIR = _settings.BASE_DIR
SHOT_ROOT = _settings.SHOT_ROOT
DIR_RAW = _settings.DIR_RAW
DIR_OUT = _settings.DIR_OUT
DIR_LOG = _settings.DIR_LOG
DIR_SHOT = _settings.DIR_SHOT
DIR_ACTION = _settings.DIR_ACTION
DIR_CONFIG = _settings.DIR_CONFIG
DIR_SELECTORS = _settings.DIR_SELECTORS
DIR_EPISODES = _settings.DIR_EPISODES
DIR_STATE = _settings.DIR_STATE
LOCAL_CONF = _settings.LOCAL_CONF

VIEWPORT_W = _settings.VIEWPORT_W
VIEWPORT_H = _settings.VIEWPORT_H
FPS = _settings.FPS
CRF = _settings.CRF
FONT = _settings.FONT
EDGE_CANDIDATES = _settings.EDGE_CANDIDATES

list_monitors = _settings.list_monitors
pick_screens = _settings.pick_screens
record_size = _settings.record_size
ensure_dirs = _settings.ensure_dirs
load_local = _settings.load_local
save_local = _settings.save_local


def load_actions(shot: str) -> dict:
    return _load_raw_shot(shot)