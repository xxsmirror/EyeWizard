# scheduler.py — 核心编排：开机续跑、优雅退出、单站管道
"""Scheduler 统筹 http_client / validator / storage / notifier，产出 RunReport。"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from src.core.contracts import DataRecord, SiteConfig, SitePlugin
from src.core.http_client import (
    CircuitBreakerTriggered,
    HttpClientError,
    SafeHttpClient,
    TransientHttpError,
)
from src.core.notifier import Notifier
from src.core.storage import Storage
from src.core.validator import validate_records

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class RunReport:
    """单站执行报告。"""
    site: str
    status: str
    valid_count: int = 0
    rejected_count: int = 0
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    preview_records: list[DataRecord] = field(default_factory=list)
    elapsed_seconds: float = 0.0
class Scheduler:
    """核心编排器：到期判断 → 单站管道 → 批量/循环调度。"""

    def __init__(
        self,
        settings: Any,
        storage: Storage,
        http_client: SafeHttpClient,
        notifier: Notifier,
        site_configs: dict[str, SiteConfig],
        plugins: dict[str, type[SitePlugin]],
        *,
        now_fn: Callable[[], datetime] | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        self._settings = settings
        self._storage = storage
        self._http_client = http_client
        self._notifier = notifier
        self._site_configs = site_configs
        self._plugins = plugins
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._stop_event = stop_event or threading.Event()
        self._tick_seconds = getattr(settings.scheduler, "tick_seconds", 10)

    def is_site_due(self, site_name: str, now: datetime) -> tuple[bool, str]:
        """判断站点是否到期。返回 (是否到期, 原因)。"""
        config = self._site_configs.get(site_name)
        if config is None:
            return False, "unknown_site"
        state = self._storage.get_site_state(site_name)
        if state is None or state.last_run_at is None:
            return True, "first_run"
        if state.cooldown_until is not None and now < state.cooldown_until:
            return False, "skipped_cooldown"
        if state.last_status == "cooldown" and state.cooldown_until is not None:
            return True, "cooldown_expired"
        elapsed = (now - state.last_run_at).total_seconds()
        if elapsed >= config.interval_seconds:
            return True, "interval_elapsed"
        return False, "not_yet_due"
    def run_site(
        self,
        site_name: str,
        *,
        dry_run: bool = False,
        force: bool = False,
    ) -> RunReport:
        """执行单站采集管道。"""
        config = self._site_configs.get(site_name)
        plugin_cls = self._plugins.get(site_name)
        if config is None:
            return RunReport(site=site_name, status="failed", error="unknown_site")
        if plugin_cls is None:
            return RunReport(site=site_name, status="failed", error="plugin_not_implemented")

        now = self._now_fn()
        start_time = now

        if not force and not dry_run:
            due, reason = self.is_site_due(site_name, now)
            if not due:
                if reason == "skipped_cooldown":
                    return RunReport(site=site_name, status="skipped_cooldown")
                return RunReport(site=site_name, status="skipped_not_due")

        prev_state = self._storage.get_site_state(site_name)
        previous_count = prev_state.last_record_count if prev_state else None
        plugin = plugin_cls()

        try:
            client = self._http_client.for_site(config)
            raw = plugin.fetch_raw(client, config)
            records = plugin.parse(raw, config)
            val_result = validate_records(records, config, previous_count=previous_count)
            elapsed = (self._now_fn() - start_time).total_seconds()

            if dry_run:
                status = "dry_run_ok" if val_result.is_valid else "dry_run_invalid"
                return RunReport(
                    site=site_name, status=status,
                    valid_count=len(val_result.valid_records),
                    rejected_count=val_result.rejected_count,
                    warnings=val_result.warnings,
                    error="; ".join(val_result.errors[:3]) if not val_result.is_valid else None,
                    preview_records=val_result.valid_records[:2],
                    elapsed_seconds=elapsed,
                )

            if val_result.is_valid:
                self._storage.save_batch_and_mark_success(
                    site_name, val_result.valid_records, run_at=now,
                )
                if prev_state and (prev_state.consecutive_failures > 0 or prev_state.last_status == "cooldown"):
                    self._notifier.notify(
                        "恢复成功",
                        f"站点 {site_name} 已恢复，采集 {len(val_result.valid_records)} 条",
                        level="INFO", site=site_name,
                    )
                for w in val_result.warnings:
                    logger.warning("站点 %s 告警: %s", site_name, w)
                return RunReport(
                    site=site_name, status="success",
                    valid_count=len(val_result.valid_records),
                    rejected_count=val_result.rejected_count,
                    warnings=val_result.warnings,
                    elapsed_seconds=elapsed,
                )
            else:
                error_msg = "; ".join(val_result.errors[:3])
                self._storage.record_run_failure(site_name, error_msg, run_at=now)
                self._notifier.notify(
                    "采集失败",
                    f"站点 {site_name} 安检不通过: {error_msg}",
                    level="ERROR", site=site_name,
                )
                return RunReport(
                    site=site_name, status="failed",
                    valid_count=len(val_result.valid_records),
                    rejected_count=val_result.rejected_count,
                    warnings=val_result.warnings,
                    error=error_msg, elapsed_seconds=elapsed,
                )

        except CircuitBreakerTriggered as exc:
            cooldown_until = now + timedelta(seconds=exc.cooldown_seconds)
            self._storage.record_run_failure(
                site_name, str(exc), cooldown_until=cooldown_until, run_at=now,
            )
            self._notifier.notify(
                "熔断触发",
                f"站点 {site_name} 熔断: {exc.reason}",
                level="ERROR", site=site_name,
            )
            return RunReport(site=site_name, status="cooldown", error=str(exc))

        except (TransientHttpError, HttpClientError) as exc:
            self._storage.record_run_failure(site_name, str(exc), run_at=now)
            state = self._storage.get_site_state(site_name)
            cf = state.consecutive_failures if state else 1
            if cf == 1 or cf % 3 == 0:
                self._notifier.notify(
                    "采集异常",
                    f"站点 {site_name} 临时故障 (第 {cf} 次): {type(exc).__name__}",
                    level="ERROR", site=site_name,
                )
            return RunReport(site=site_name, status="failed", error=str(exc))

        except Exception as exc:
            self._storage.record_run_failure(site_name, str(exc), run_at=now)
            state = self._storage.get_site_state(site_name)
            cf = state.consecutive_failures if state else 1
            if cf == 1 or cf % 3 == 0:
                self._notifier.notify(
                    "采集异常",
                    f"站点 {site_name} 未知异常 (第 {cf} 次): {type(exc).__name__}",
                    level="ERROR", site=site_name,
                )
            return RunReport(site=site_name, status="failed", error=str(exc))

    def run_once(
        self,
        *,
        target_site: str | None = None,
        dry_run: bool = False,
        force: bool = False,
    ) -> list[RunReport]:
        """顺序遍历待跑站点，单站异常不影响后续。"""
        reports: list[RunReport] = []
        sites_to_run = [target_site] if target_site else [
            name for name, cfg in self._site_configs.items() if cfg.enabled
        ]
        for site_name in sites_to_run:
            if self._stop_event.is_set():
                break
            if site_name not in self._site_configs:
                reports.append(RunReport(site=site_name, status="failed", error="unknown_site"))
                continue
            try:
                report = self.run_site(site_name, dry_run=dry_run, force=force)
                reports.append(report)
            except Exception as exc:
                reports.append(RunReport(site=site_name, status="failed", error=str(exc)))
        return reports

    def run_loop(self, *, target_site: str | None = None) -> None:
        """循环调度，每轮间隔 tick_seconds，使用 stop_event.wait 等待。"""
        logger.info("调度器进入循环模式，tick=%ds", self._tick_seconds)
        while not self._stop_event.is_set():
            reports = self.run_once(target_site=target_site)
            for r in reports:
                # skipped_not_due 是循环模式下的常态跳过，挂机时每 10 秒刷屏，降级为 debug
                if r.status == "skipped_not_due":
                    logger.debug("站点 %s: status=%s valid=%d rejected=%d",
                                 r.site, r.status, r.valid_count, r.rejected_count)
                else:
                    logger.info("站点 %s: status=%s valid=%d rejected=%d",
                                r.site, r.status, r.valid_count, r.rejected_count)
            self._stop_event.wait(timeout=self._tick_seconds)
        logger.info("调度器已退出循环")