# test_http_client.py — 安全发包器离线单测（MockTransport + 假 clock/sleep/rng）
"""覆盖：正常请求、域名限速、503 重试、429/403 熔断、Cloudflare 盾、Cookie 注入。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from src.core.contracts import SiteConfig
from src.core.http_client import (
    CircuitBreakerTriggered,
    HttpClientError,
    SafeHttpClient,
    TransientHttpError,
)


class FakeClock:
    """可手动推进的假时钟。"""
    def __init__(self, start: float = 0.0):
        self._now = start
    def __call__(self) -> float:
        return self._now
    def advance(self, seconds: float) -> None:
        self._now += seconds


@pytest.fixture
def fake_clock():
    return FakeClock()


@pytest.fixture
def sleep_log(fake_clock):
    """记录 sleep 调用并推进假时钟。"""
    log: list[float] = []
    def _sleep(seconds: float) -> None:
        log.append(seconds)
        fake_clock.advance(seconds)
    return log, _sleep


def _make_settings(**overrides) -> Any:
    """构造 HttpSettings-like 对象。"""
    from src.core.registry import HttpSettings
    defaults = dict(max_retries=2, backoff_base_seconds=0.01, cooldown_seconds=60.0)
    defaults.update(overrides)
    return HttpSettings(**defaults)


class TestNormalRequest:
    """get_json / get_text 正常工作。"""

    def test_get_json(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"key": "value"})
        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(_make_settings(), transport=transport)
        with client:
            site = client.for_site(SiteConfig(name="test"))
            result = site.get_json("https://api.example.com/data")
            assert result == {"key": "value"}

    def test_get_text(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="hello world")
        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(_make_settings(), transport=transport)
        with client:
            site = client.for_site(SiteConfig(name="test"))
            result = site.get_text("https://api.example.com/data")
            assert result == "hello world"

    def test_custom_params_and_headers(self):
        captured: dict[str, Any] = {}
        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["headers"] = dict(request.headers)
            return httpx.Response(200, json=[])
        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(_make_settings(), transport=transport)
        with client:
            site = client.for_site(SiteConfig(name="test"))
            site.get_json("https://api.example.com/data", params={"q": "1"},
                          headers={"X-Custom": "yes"})
            assert captured["headers"].get("x-custom") == "yes"

    def test_default_ua(self):
        captured: dict[str, str] = {}
        def handler(request: httpx.Request) -> httpx.Response:
            captured["ua"] = request.headers.get("user-agent", "")
            return httpx.Response(200, json=[])
        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(_make_settings(), transport=transport)
        with client:
            site = client.for_site(SiteConfig(name="test"))
            site.get_json("https://api.example.com/")
            assert "Mozilla" in captured["ua"]
class TestRateLimiting:
    """域名限速 + 不同域名互不阻塞。"""

    def test_same_domain_triggers_wait(self, fake_clock):
        log: list[float] = []
        def _sleep(seconds: float) -> None:
            log.append(seconds)
            fake_clock.advance(seconds)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"ok": True})

        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(
            _make_settings(), transport=transport,
            clock_fn=fake_clock, sleep_fn=_sleep, rng_fn=lambda a, b: 0.0,
        )
        with client:
            site = client.for_site(SiteConfig(
                name="test", min_delay_seconds=5.0, jitter_seconds=0.0,
            ))
            site.get_json("https://api.example.com/a")
            site.get_json("https://api.example.com/b")
            assert len(log) == 1
            assert log[0] == pytest.approx(5.0)

    def test_different_domains_no_wait(self, fake_clock):
        log: list[float] = []
        def _sleep(seconds: float) -> None:
            log.append(seconds)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"ok": True})

        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(
            _make_settings(), transport=transport,
            clock_fn=fake_clock, sleep_fn=_sleep, rng_fn=lambda a, b: 0.0,
        )
        with client:
            site = client.for_site(SiteConfig(
                name="test", min_delay_seconds=5.0, jitter_seconds=0.0,
            ))
            site.get_json("https://a.example.com/")
            site.get_json("https://b.example.com/")
            assert len(log) == 0


class TestRetryLogic:
    """503 重试成功 + 重试耗尽抛 TransientHttpError。"""

    def test_503_retry_success(self, fake_clock):
        log: list[float] = []
        def _sleep(seconds: float) -> None:
            log.append(seconds)

        call_count = [0]
        def handler(request: httpx.Request) -> httpx.Response:
            call_count[0] += 1
            if call_count[0] <= 2:
                return httpx.Response(503)
            return httpx.Response(200, json={"ok": True})

        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(
            _make_settings(max_retries=3), transport=transport,
            clock_fn=fake_clock, sleep_fn=_sleep, rng_fn=lambda a, b: 0.0,
        )
        with client:
            site = client.for_site(SiteConfig(name="test"))
            result = site.get_json("https://api.example.com/")
            assert result == {"ok": True}
            assert call_count[0] == 3

    def test_503_retry_exhausted(self, fake_clock):
        log: list[float] = []
        def _sleep(seconds: float) -> None:
            log.append(seconds)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503)

        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(
            _make_settings(max_retries=2), transport=transport,
            clock_fn=fake_clock, sleep_fn=_sleep, rng_fn=lambda a, b: 0.0,
        )
        with client:
            site = client.for_site(SiteConfig(name="test"))
            with pytest.raises(TransientHttpError):
                site.get_json("https://api.example.com/")
class TestCircuitBreaker:
    """429 / 403 熔断 + Cloudflare 盾。"""

    def test_429_integer_retry_after(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, headers={"Retry-After": "120"})
        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(_make_settings(), transport=transport)
        with client:
            site = client.for_site(SiteConfig(name="test"))
            with pytest.raises(CircuitBreakerTriggered) as exc_info:
                site.get_json("https://api.example.com/")
            assert exc_info.value.status_code == 429
            assert exc_info.value.retry_after_seconds == 120.0
            assert exc_info.value.cooldown_seconds == 120.0

    def test_429_http_date_retry_after(self):
        from datetime import datetime, timezone, timedelta
        future = (datetime.now(timezone.utc) + timedelta(seconds=90)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, headers={"Retry-After": future})
        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(_make_settings(), transport=transport)
        with client:
            site = client.for_site(SiteConfig(name="test"))
            with pytest.raises(CircuitBreakerTriggered) as exc_info:
                site.get_json("https://api.example.com/")
            assert exc_info.value.retry_after_seconds is not None
            assert 80 < exc_info.value.retry_after_seconds < 100

    def test_403_no_retry(self):
        call_count = [0]
        def handler(request: httpx.Request) -> httpx.Response:
            call_count[0] += 1
            return httpx.Response(403)
        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(_make_settings(max_retries=5), transport=transport)
        with client:
            site = client.for_site(SiteConfig(name="test"))
            with pytest.raises(CircuitBreakerTriggered):
                site.get_json("https://api.example.com/")
            assert call_count[0] == 1

    def test_cloudflare_shield_html(self):
        html = "<html><head><title>Just a moment...</title></head></html>"
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=html)
        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(_make_settings(), transport=transport)
        with client:
            site = client.for_site(SiteConfig(name="test"))
            with pytest.raises(CircuitBreakerTriggered) as exc_info:
                site.get_json("https://api.example.com/")
            assert exc_info.value.reason == "cloudflare_challenge"


class TestCookieInjection:
    """Cookie 文件正常注入 + 缺失拒绝。"""

    def test_cookie_injected(self, tmp_path):
        cookie_file = tmp_path / "cookies.txt"
        cookie_file.write_text("session=abc123; token=xyz", encoding="utf-8")
        captured: dict[str, str] = {}
        def handler(request: httpx.Request) -> httpx.Response:
            captured["cookie"] = request.headers.get("cookie", "")
            return httpx.Response(200, json=[])
        transport = httpx.MockTransport(handler)
        client = SafeHttpClient(_make_settings(), transport=transport)
        with client:
            cfg = SiteConfig(name="test", cookie_file=str(cookie_file))
            site = client.for_site(cfg)
            site.get_json("https://api.example.com/")
            assert captured["cookie"] == "session=abc123; token=xyz"

    def test_cookie_file_missing(self, tmp_path):
        transport = httpx.MockTransport(lambda r: httpx.Response(200, json=[]))
        client = SafeHttpClient(_make_settings(), transport=transport)
        with client:
            cfg = SiteConfig(name="test", cookie_file=str(tmp_path / "nonexistent.txt"))
            with pytest.raises(FileNotFoundError):
                client.for_site(cfg)