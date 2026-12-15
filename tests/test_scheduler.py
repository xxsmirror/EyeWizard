# test_scheduler.py — 调度器离线闭环单测
"""假插头 + tmp_path SQLite + 虚拟时钟，覆盖全场景。"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from src.core.contracts import DataRecord, HttpClientProtocol, SiteConfig, SitePlugin
from src.core.http_client import CircuitBreakerTriggered, SafeHttpClient
from src.core.notifier import Notifier
from src.core.registry import AppSettings, NotifierSettings, SchedulerSettings
from src.core.scheduler import RunReport, Scheduler
from src.core.storage import Storage


# ── 虚拟时钟 ─────────────────────────────────────────────

class FakeClock:
    """可手动推进的虚拟时钟。"""
    def __init__(self, start: datetime | None = None):
        self._now = start or datetime(2025, 1, 1, tzinfo=timezone.utc)
    def __call__(self) -> datetime:
        return self._now
    def advance(self, **kwargs) -> None:
        self._now = self._now + timedelta(**kwargs)


# ── 假插头基类 ───────────────────────────────────────────

class FakePlugin(SitePlugin):
    """可配置行为的假插头。"""
    site_name: str = "fake"
    fetch_raises: Exception | None = None
    parse_returns: list[DataRecord] | None = None

    def fetch_raw(self, client: HttpClientProtocol, config: SiteConfig) -> Any:
        if self.fetch_raises:
            raise self.fetch_raises
        return {"fake": True}

    def parse(self, raw_data: Any, config: SiteConfig) -> list[DataRecord]:
        if self.parse_returns is not None:
            return self.parse_returns
        if self.fetch_raises:
            return []
        return [
            DataRecord(
                site=config.name, category="Test", item_key="item1",
                item_name="Item 1", value=100.0, unit="chaos",
                collected_at=datetime.now(timezone.utc),
            ),
        ]


class BrokenPlugin(SitePlugin):
    site_name: str = "broken"
    def fetch_raw(self, client, config):
        raise RuntimeError("模拟网络崩溃")
    def parse(self, raw_data, config):
        return []


class EmptyPlugin(SitePlugin):
    """返回空列表的插头（模拟静默抓空）。"""
    site_name: str = "empty_site"
    def fetch_raw(self, client, config):
        return {}
    def parse(self, raw_data, config):
        return []


class CircuitPlugin(SitePlugin):
    """触发熔断的插头。"""
    site_name: str = "circuit_site"
    def fetch_raw(self, client, config):
        raise CircuitBreakerTriggered("触发熔断", cooldown_seconds=60.0)
    def parse(self, raw_data, config):
        return []


# ── 假通知器 ─────────────────────────────────────────────

class FakeNotifier:
    """记录所有通知调用，不实际发送。"""
    def __init__(self):
        self.calls: list[dict[str, Any]] = []
    def notify(self, title, message, *, level="INFO", site=None):
        self.calls.append({"title": title, "message": message, "level": level, "site": site})
        return True


# ── 辅助 ─────────────────────────────────────────────────

def _make_settings(tick=10):
    return AppSettings(
        notifier=NotifierSettings(enabled=True, console=True),
        scheduler=SchedulerSettings(tick_seconds=tick),
    )


def _make_config(name="test", **kw):
    defaults = dict(enabled=True, interval_seconds=60, min_expected_records=1)
    defaults.update(kw)
    return SiteConfig(name=name, **defaults)


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "test.db"


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def storage(db_path):
    with Storage(str(db_path)) as s:
        yield s


@pytest.fixture
def http_client():
    return SafeHttpClient()


@pytest.fixture
def notifier():
    return FakeNotifier()


@pytest.fixture
def scheduler(storage, http_client, notifier, clock):
    settings = _make_settings()
    return Scheduler(
        settings=settings, storage=storage, http_client=http_client,
        notifier=notifier, site_configs={}, plugins={}, now_fn=clock,
    )
# ── 测试用例 ─────────────────────────────────────────────

class TestSuccessPath:
    """正常采集落盘。"""

    def test_normal_success(self, scheduler, storage, clock):
        config = _make_config("test")
        scheduler._site_configs = {"test": config}
        scheduler._plugins = {"test": FakePlugin}
        report = scheduler.run_site("test", force=True)
        assert report.status == "success"
        assert report.valid_count >= 1
        state = storage.get_site_state("test")
        assert state is not None
        assert state.last_status == "success"
        assert state.consecutive_failures == 0


class TestFirstRun:
    """开机首次立即补跑。"""

    def test_first_run_due(self, scheduler, storage, clock):
        config = _make_config("test", interval_seconds=9999)
        scheduler._site_configs = {"test": config}
        scheduler._plugins = {"test": FakePlugin}
        due, reason = scheduler.is_site_due("test", clock())
        assert due is True
        assert reason == "first_run"


class TestIntervalSkip:
    """未到间隔跳过，越过间隔再跑。"""

    def test_skip_when_not_due(self, scheduler, storage, clock):
        config = _make_config("test", interval_seconds=300)
        scheduler._site_configs = {"test": config}
        scheduler._plugins = {"test": FakePlugin}
        report = scheduler.run_site("test", force=True)
        assert report.status == "success"
        clock.advance(seconds=100)
        report = scheduler.run_site("test")
        assert report.status == "skipped_not_due"
        clock.advance(seconds=250)
        report = scheduler.run_site("test")
        assert report.status == "success"


class TestFailureNoFlood:
    """失败后按 last_run_at 等待而非狂刷。"""

    def test_failure_then_wait(self, scheduler, storage, clock):
        config = _make_config("test", interval_seconds=300)
        scheduler._site_configs = {"test": config}
        scheduler._plugins = {"test": BrokenPlugin}
        report = scheduler.run_site("test", force=True)
        assert report.status == "failed"
        state = storage.get_site_state("test")
        assert state.consecutive_failures == 1
        clock.advance(seconds=100)
        report = scheduler.run_site("test")
        assert report.status == "skipped_not_due"
class TestCooldown:
    """熔断 → cooldown → 跳过 → 冷却过期 → 恢复。"""

    def test_cooldown_lifecycle(self, scheduler, storage, clock, notifier):
        config = _make_config("test", interval_seconds=60)
        scheduler._site_configs = {"test": config}
        scheduler._plugins = {"test": CircuitPlugin}
        report = scheduler.run_site("test", force=True)
        assert report.status == "cooldown"
        state = storage.get_site_state("test")
        assert state.last_status == "cooldown"
        assert state.cooldown_until is not None
        clock.advance(seconds=30)
        due, reason = scheduler.is_site_due("test", clock())
        assert due is False
        assert reason == "skipped_cooldown"
        report = scheduler.run_site("test")
        assert report.status == "skipped_cooldown"
        clock.advance(seconds=40)
        due, reason = scheduler.is_site_due("test", clock())
        assert due is True
        assert reason == "cooldown_expired"


class TestSilentFail:
    """静默抓空拦截写库并触发告警。"""

    def test_empty_records_triggers_failure(self, scheduler, storage, clock, notifier):
        config = _make_config("empty_site", min_expected_records=5)
        scheduler._site_configs = {"empty_site": config}
        scheduler._plugins = {"empty_site": EmptyPlugin}
        report = scheduler.run_site("empty_site", force=True)
        assert report.status == "failed"
        assert report.valid_count == 0
        state = storage.get_site_state("empty_site")
        assert state.consecutive_failures == 1
        assert any(c["level"] == "ERROR" for c in notifier.calls)


class TestIsolation:
    """多站故障隔离：站 A 崩溃，站 B 依然成功。"""

    def test_site_isolation(self, scheduler, storage, clock):
        config_a = _make_config("site_a", interval_seconds=60)
        config_b = _make_config("site_b", interval_seconds=60)
        scheduler._site_configs = {"site_a": config_a, "site_b": config_b}
        scheduler._plugins = {"site_a": BrokenPlugin, "site_b": FakePlugin}
        reports = scheduler.run_once(force=True)
        assert len(reports) == 2
        assert reports[0].status == "failed"
        assert reports[1].status == "success"


class TestDryRun:
    """dry_run 零副作用。"""

    def test_dry_run_no_side_effects(self, scheduler, storage, clock, notifier):
        config = _make_config("test")
        scheduler._site_configs = {"test": config}
        scheduler._plugins = {"test": FakePlugin}
        report = scheduler.run_site("test", dry_run=True, force=True)
        assert report.status in ("dry_run_ok", "dry_run_invalid")
        assert len(report.preview_records) <= 2
        state = storage.get_site_state("test")
        assert state is None
        assert len(notifier.calls) == 0


class TestStopEvent:
    """stop_event 优雅退出：第一站正常落盘，第二站不启动。"""

    def test_stop_event_exits_loop(self, scheduler, storage, clock):
        import threading
        config_a = _make_config("site_a", interval_seconds=60)
        config_b = _make_config("site_b", interval_seconds=60)
        scheduler._site_configs = {"site_a": config_a, "site_b": config_b}
        scheduler._plugins = {"site_a": FakePlugin, "site_b": FakePlugin}
        stop_event = threading.Event()
        scheduler._stop_event = stop_event
        call_count = [0]
        original_run_site = scheduler.run_site
        def patched_run_site(site_name, **kw):
            call_count[0] += 1
            if call_count[0] >= 1:
                stop_event.set()
            return original_run_site(site_name, **kw)
        scheduler.run_site = patched_run_site
        reports = scheduler.run_once(force=True)
        assert len(reports) == 1
        assert reports[0].status == "success"