# -*- coding: utf-8 -*-
"""命令行入口：--check-config 阶段 A 静态校验；其余转 legacy 录制路径。"""
from __future__ import annotations

import argparse
import sys

from .exit_codes import ExitCode


def _check_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="record.py", add_help=False)
    parser.add_argument("--check-config", action="store_true")
    parser.add_argument("--shot", default="E02_S01")
    parser.add_argument("--episode", type=int, default=None)
    parser.add_argument("--env", default=None)
    return parser


def run_check_config(argv: list[str]) -> int:
    from . import config_loader as loader
    from . import validators as v

    args, _ = _check_parser().parse_known_args(argv)
    issues = []
    try:
        env = loader.load_environment(args.env)
        roles = loader.load_roles()
        recording = loader.load_recording()
        issues.extend(v.validate_environment(env, recording))

        episode = loader.load_episode(args.episode) if args.episode else None
        if episode is not None:
            issues.extend(v.validate_episode(episode))

        page_cache: dict = {}
        for shot_name in [s.strip() for s in args.shot.split(",") if s.strip()]:
            shot = loader.load_shot(shot_name)
            for page in sorted(loader._referenced_pages(shot)):
                if page in page_cache:
                    continue
                try:
                    page_cache[page] = loader.load_page(page)
                except Exception:
                    pass
            issues.extend(
                v.validate_shot(
                    shot,
                    env=env,
                    roles=roles,
                    pages=page_cache,
                    episode=episode,
                    audio_target=loader.audio_target_seconds(shot_name),
                )
            )
    except Exception as exc:  # 配置读取/解析失败统一按配置错误
        print(f"配置读取失败：{type(exc).__name__}: {exc}")
        return int(ExitCode.CONFIG_ERROR)

    for issue in issues:
        print(issue.format())
    if v.has_error(issues):
        errs = sum(1 for i in issues if i.severity == "error")
        warns = len(issues) - errs
        print(f"配置校验失败：{errs} 个错误，{warns} 条告警")
        return int(ExitCode.CONFIG_ERROR)
    print(f"配置校验通过（{len(issues)} 条告警）")
    return int(ExitCode.SUCCESS)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--check-config" in argv:
        return run_check_config(argv)
    from .legacy_runner import main as legacy_main

    return legacy_main(argv)


if __name__ == "__main__":
    sys.exit(main())