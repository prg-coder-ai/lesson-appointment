# -*- coding: utf-8 -*-
"""命令行入口：--check-config 阶段 A 静态校验；其余转 legacy 录制路径。"""
from __future__ import annotations

import argparse
import re
import sys

from . import settings
from .exit_codes import ExitCode


def _check_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="record.py", add_help=False)
    parser.add_argument("--check-config", action="store_true")
    parser.add_argument("--shot", default="E02_S01")
    parser.add_argument("--episode", default=None)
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

        issue_type = v.ConfigIssue
        ep_filter = [int(x) for x in str(args.episode or "").split(",") if x.strip()]
        episode_cache: dict[int, object | None] = {}

        def episode_for(shot_name: str):
            """按镜号自动取所属集，让 57 镜可一次校验；显式 --episode N 仍强制覆盖。"""
            no = ep_filter[0] if len(ep_filter) == 1 else None
            if no is None:
                match = re.match(r"^E(\d{2})_S\d{2}$", shot_name)
                no = int(match.group(1)) if match else 0
            if no not in episode_cache:
                try:
                    episode_cache[no] = loader.load_episode(no)
                    issues.extend(v.validate_episode(episode_cache[no]))
                except Exception as exc:
                    episode_cache[no] = None
                    issues.append(
                        issue_type("EPISODE_MISSING", "error", f"episodes/第{no}集.json", "episode", "存在", f"{type(exc).__name__}: {exc}")
                    )
            return episode_cache[no]

        for no in ep_filter:
            episode_for(f"E{no:02d}_S01")

        page_cache: dict = {}
        # S16 选择器库本身也要校验；此前 write 了规则却没在 CLI 调用，页面档案缺失
        # 只会被静默吞掉，静态校验因此长期假绿。
        for name in sorted(p.stem for p in settings.DIR_SELECTORS.glob("*.json")):
            try:
                page_cache[name] = loader.load_page(name)
            except Exception as exc:
                issues.append(
                    issue_type("SELECTOR_PAGE_INVALID", "error", f"selectors/{name}.json", "page", "可解析", f"{type(exc).__name__}: {exc}")
                )
        issues.extend(v.validate_selectors(page_cache))
        for shot_name in [s.strip() for s in args.shot.split(",") if s.strip()]:
            shot = loader.load_shot(shot_name)
            for page in sorted(loader._referenced_pages(shot)):
                if page in page_cache:
                    continue
                try:
                    page_cache[page] = loader.load_page(page)
                except Exception as exc:
                    # 引用到的页面档案缺失必须报错，不能再静默跳过造成假绿。
                    issues.append(
                        issue_type("SELECTOR_PAGE_MISSING", "error", f"selectors/{page}.json", "page", "存在", f"{type(exc).__name__}: {exc}")
                    )
            issues.extend(
                v.validate_shot(
                    shot,
                    env=env,
                    roles=roles,
                    pages=page_cache,
                    episode=episode_for(shot_name),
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


INTERACTIVE_FLAGS = ("console", "--console", "--interactive", "-i")


def main(argv: list[str] | None = None) -> int:
    """分流规则（附录 A 命令行兼容矩阵）：

    --check-config              → 阶段 A 静态校验（不变）
    --interactive/console/-i    → 交互式控制台（FR-C10.1）
    无任何参数                   → 交互式控制台（Q-C01：原批处理入口改为交互式）
    其余带参调用                 → legacy 录制链路（参数、退出码、行为一律不变）
    """
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--check-config" in argv:
        return run_check_config(argv)
    if not argv or argv[0] in INTERACTIVE_FLAGS:
        from .console import run_console

        return run_console([a for a in argv[1:] if a not in INTERACTIVE_FLAGS])
    from .legacy_runner import main as legacy_main

    return legacy_main(argv)


if __name__ == "__main__":
    sys.exit(main())