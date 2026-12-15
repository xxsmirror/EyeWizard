# main.py — 唯一 CLI 入口：python -m src.main
"""轻量 .env 加载、日志初始化、argparse CLI、信号处理、资源管理。"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from src.core.registry import AppSettings, load_settings, load_site_configs, discover_plugins
from src.core.storage import Storage
from src.core.http_client import SafeHttpClient
from src.core.notifier import Notifier
from src.core.scheduler import Scheduler

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
logger = logging.getLogger(__name__)


def load_dotenv_file(path: Path) -> None:
    """轻量 .env 解析：跳过注释/空行，去除引号，setdefault 写入。"""
    if not path.exists():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ.setdefault(key, value)


def setup_logging(logging_cfg) -> None:
    """配置控制台 + RotatingFileHandler。"""
    level_name = getattr(logging_cfg, "level", "INFO")
    level = getattr(logging, level_name.upper(), logging.INFO)
    log_file = getattr(logging_cfg, "log_file", "logs/eyewizard.log")
    max_bytes = getattr(logging_cfg, "max_bytes", 5_242_880)
    backup_count = getattr(logging_cfg, "backup_count", 3)
    p = Path(log_file)
    if not p.is_absolute():
        p = _PROJECT_ROOT / p
    p.parent.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(level)
    console.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    root.addHandler(console)
    file_handler = RotatingFileHandler(str(p), maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8")
    file_handler.setLevel(level)
    file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    root.addHandler(file_handler)

def _cmd_list(site_configs, plugins) -> int:
    """打印站点清单。"""
    print(f"{'站点':<20} {'启用':<6} {'间隔(s)':<10} {'插件':<12} {'状态'}")
    print("-" * 70)
    for name, cfg in site_configs.items():
        plugin_status = "已实现" if name in plugins else "未实现/待接入"
        try:
            with Storage() as s:
                state = s.get_site_state(name)
            if state:
                db_status = f"last={state.last_status}, cf={state.consecutive_failures}"
            else:
                db_status = "未运行"
        except Exception:
            db_status = "N/A"
        enabled = "是" if cfg.enabled else "否"
        print(f"{name:<20} {enabled:<6} {cfg.interval_seconds:<10} {plugin_status:<12} {db_status}")
    return 0


def _print_reports(reports, dry_run: bool = False) -> int:
    """打印 RunReport 摘要，返回退出码。"""
    has_failure = False
    for r in reports:
        status_icon = {"success": "+", "dry_run_ok": "o", "skipped_not_due": ">",
                       "skipped_cooldown": "|", "failed": "X", "cooldown": "!",
                       "dry_run_invalid": "~"}.get(r.status, "?")
        line = f"[{status_icon}] {r.site}: {r.status} (valid={r.valid_count}, rejected={r.rejected_count}"
        if r.error:
            line += f", error={r.error[:80]}"
        line += ")"
        print(line)
        if r.status in ("failed", "cooldown"):
            has_failure = True
        if dry_run and r.preview_records:
            for rec in r.preview_records:
                print(f"    预览: {rec.category}/{rec.item_key} = {rec.value} {rec.unit}")
    return 1 if has_failure else 0


def main(argv: list[str] | None = None) -> int:
    """主入口，返回退出码。"""
    parser = argparse.ArgumentParser(
        prog="eyewizard",
        description="本地优先的通用底座 + 网站插头数据采集与监控框架",
    )
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--list", action="store_true", help="列出所有站点配置与状态")
    actions.add_argument("--once", action="store_true", help="单次执行")
    actions.add_argument("--loop", action="store_true", help="循环执行")
    parser.add_argument("--site", type=str, default=None, help="指定单站")
    parser.add_argument("--dry-run", action="store_true", help="演练模式（仅 --once）")
    parser.add_argument("--force", action="store_true", help="强制运行（仅 --once）")

    args = parser.parse_args(argv)
    load_dotenv_file(_PROJECT_ROOT / ".env")
    settings = load_settings()
    setup_logging(settings.logging)

    if args.dry_run and not args.once:
        print("错误: --dry-run 仅限与 --once 组合", file=sys.stderr)
        return 1
    if args.force and not args.once:
        print("错误: --force 仅限与 --once 组合", file=sys.stderr)
        return 1
    if args.force and args.loop:
        print("错误: --force 不能与 --loop 同用", file=sys.stderr)
        return 1

    site_configs = load_site_configs()
    plugins = discover_plugins()

    if args.list:
        return _cmd_list(site_configs, plugins)

    if args.site and args.site not in site_configs:
        print(f"错误: 未知站点 '{args.site}'", file=sys.stderr)
        return 1

    import threading
    stop_event = threading.Event()
    if args.loop:
        def _signal_handler(signum, frame):
            print(f"\n收到信号 {signum}，正在优雅退出...", file=sys.stderr)
            stop_event.set()
        signal.signal(signal.SIGINT, _signal_handler)
        try:
            signal.signal(signal.SIGTERM, _signal_handler)
        except (AttributeError, ValueError):
            pass

    with Storage(settings.storage.db_path, settings.storage.busy_timeout_ms) as storage, \
         SafeHttpClient(settings.http) as http_client, \
         Notifier(settings.notifier) as notifier:
        scheduler = Scheduler(
            settings=settings, storage=storage, http_client=http_client,
            notifier=notifier, site_configs=site_configs, plugins=plugins,
            stop_event=stop_event,
        )
        if args.once:
            reports = scheduler.run_once(
                target_site=args.site, dry_run=args.dry_run, force=args.force,
            )
            return _print_reports(reports, dry_run=args.dry_run)
        if args.loop:
            scheduler.run_loop(target_site=args.site)
            return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())