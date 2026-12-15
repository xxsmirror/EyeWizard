# http_client.py — 安全发包器（限速 + 重试 + 熔断 + Cookie 注入）
"""域名级限速、指数退避重试、429/403 熔断、Cloudflare 盾检测。"""

from __future__ import annotations

import os
import random
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from src.core.contracts import SiteConfig

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


# ── 异常体系 ──────────────────────────────────────────────

class HttpClientError(Exception):
    """HTTP 客户端基类异常。"""
    def __init__(self, message: str, *, status_code: int | None = None, url: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.url = url


class TransientHttpError(HttpClientError):
    """临时故障（5xx / 超时 / 网络断连）重试耗尽后抛出。"""


class CircuitBreakerTriggered(HttpClientError):
    """防封熔断：429 / 403 / 人机验证盾触发，立刻中断。"""
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        reason: str = "",
        retry_after_seconds: float | None = None,
        cooldown_seconds: float = 0.0,
        url: str = "",
    ):
        super().__init__(message, status_code=status_code, url=url)
        self.reason = reason
        self.retry_after_seconds = retry_after_seconds
        self.cooldown_seconds = cooldown_seconds


# ── Cloudflare 盾特征 ─────────────────────────────────────

_CF_SHIELD_MARKERS = (
    "Just a moment...",
    "cf-browser-verification",
    "Attention Required! | Cloudflare",
    "cf-mitigated",
)


def _is_cloudflare_shield(text: str) -> bool:
    lower = text.lower()
    return any(m.lower() in lower for m in _CF_SHIELD_MARKERS)


# ── Cookie 加载 ───────────────────────────────────────────

def _load_cookie(cookie_file: str) -> str:
    p = Path(cookie_file)
    if not p.is_absolute():
        p = _PROJECT_ROOT / p
    if not p.exists():
        raise FileNotFoundError(f"Cookie 文件不存在: {cookie_file}")
    content = p.read_text(encoding="utf-8").strip()
    if not content:
        raise ValueError(f"Cookie 文件内容为空: {cookie_file}")
    return content
# ── 站点绑定视图 ──────────────────────────────────────────

class _SiteClient:
    """站点绑定视图，实现 HttpClientProtocol。"""

    def __init__(self, parent: "SafeHttpClient", config: SiteConfig) -> None:
        self._parent = parent
        self._config = config
        self._cookie_header: str | None = None
        if config.cookie_file:
            self._cookie_header = _load_cookie(config.cookie_file)
        parent._current_min_delay = config.min_delay_seconds
        parent._current_jitter = config.jitter_seconds

    def get_json(self, url: str, *, params: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None) -> Any:
        return self._parent._request(
            url, params=params, headers=headers,
            cookie=self._cookie_header, expect_json=True,
        )

    def get_text(self, url: str, *, params: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None) -> str:
        return self._parent._request(
            url, params=params, headers=headers,
            cookie=self._cookie_header, expect_json=False,
        )


# ── 核心发包器 ────────────────────────────────────────────

class SafeHttpClient:
    """安全 HTTP 客户端：限速 + 重试 + 熔断 + Cookie 注入。"""

    def __init__(
        self,
        http_settings: Any = None,
        *,
        transport: httpx.BaseTransport | None = None,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
        rng_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        if http_settings is None:
            from src.core.registry import load_settings
            http_settings = load_settings().http
        elif hasattr(http_settings, "http"):
            http_settings = http_settings.http

        self._ua = http_settings.default_user_agent
        self._max_retries = http_settings.max_retries
        self._backoff_base = http_settings.backoff_base_seconds
        self._cooldown_default = float(http_settings.cooldown_seconds)
        self._proxy_config = getattr(http_settings, "proxy", None)

        self._transport = transport
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._rng = rng_fn
        self._last_request_at: dict[str, float] = {}
        self._client: httpx.Client | None = None
        self._current_min_delay: float = 2.0
        self._current_jitter: float = 1.0

    def __enter__(self) -> "SafeHttpClient":
        self._ensure_client()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def _ensure_client(self) -> httpx.Client:
        if self._client is not None:
            return self._client
        proxy = os.environ.get("EYEWIZARD_PROXY") or self._proxy_config or None
        kwargs: dict[str, Any] = {}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        if proxy:
            kwargs["proxy"] = proxy
        self._client = httpx.Client(**kwargs)
        return self._client

    def for_site(self, site_config: SiteConfig) -> _SiteClient:
        return _SiteClient(self, site_config)
    def _request(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        cookie: str | None = None,
        expect_json: bool = True,
    ) -> Any:
        netloc = urlparse(url).netloc
        merged_headers = {"User-Agent": self._ua}
        if cookie:
            merged_headers["Cookie"] = cookie
        if headers:
            merged_headers.update(headers)

        max_attempts = self._max_retries + 1
        for attempt in range(max_attempts):
            self._enforce_rate_limit(netloc)
            try:
                client = self._ensure_client()
                resp = client.get(url, params=params, headers=merged_headers)
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt < self._max_retries:
                    self._backoff(attempt)
                    continue
                raise TransientHttpError(
                    f"网络临时故障重试耗尽: {type(exc).__name__}", url=url
                ) from exc

            if resp.status_code in (429, 403):
                retry_after = self._parse_retry_after(resp)
                cooldown = max(retry_after or 0.0, self._cooldown_default)
                raise CircuitBreakerTriggered(
                    f"HTTP {resp.status_code} 触发熔断",
                    status_code=resp.status_code,
                    reason="rate_limited_or_forbidden",
                    retry_after_seconds=retry_after,
                    cooldown_seconds=cooldown,
                    url=url,
                )

            if resp.status_code in (500, 502, 503, 504):
                if attempt < self._max_retries:
                    self._backoff(attempt)
                    continue
                raise TransientHttpError(
                    f"5xx 重试耗尽: HTTP {resp.status_code}",
                    status_code=resp.status_code, url=url,
                )

            if 200 <= resp.status_code < 300:
                text = resp.text
                if _is_cloudflare_shield(text):
                    raise CircuitBreakerTriggered(
                        "检测到 Cloudflare 人机验证盾",
                        status_code=resp.status_code,
                        reason="cloudflare_challenge",
                        retry_after_seconds=None,
                        cooldown_seconds=self._cooldown_default,
                        url=url,
                    )
                if expect_json:
                    try:
                        return resp.json()
                    except Exception:
                        raise HttpClientError(
                            "响应非合法 JSON", status_code=resp.status_code, url=url
                        )
                return text

            raise HttpClientError(
                f"HTTP {resp.status_code}", status_code=resp.status_code, url=url
            )

        raise TransientHttpError("重试耗尽", url=url)

    def _enforce_rate_limit(self, netloc: str) -> None:
        now = self._clock()
        last = self._last_request_at.get(netloc)
        if last is not None:
            elapsed = now - last
            required = self._current_min_delay + self._rng(0, self._current_jitter)
            if elapsed < required:
                self._sleep(required - elapsed)
        self._last_request_at[netloc] = self._clock()

    def _backoff(self, attempt: int) -> None:
        delay = self._backoff_base * (2 ** attempt) + self._rng(0, 0.5)
        self._sleep(delay)

    @staticmethod
    def _parse_retry_after(resp: httpx.Response) -> float | None:
        val = resp.headers.get("Retry-After")
        if val is None:
            return None
        val = val.strip()
        try:
            return float(val)
        except ValueError:
            pass
        try:
            dt = parsedate_to_datetime(val)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            delta = dt - datetime.now(timezone.utc)
            return max(delta.total_seconds(), 0.0)
        except Exception:
            return None