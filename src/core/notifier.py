# notifier.py — 统一通知出口（控制台 + Webhook，Fail-Safe）
"""控制台通道 + Webhook 通道；任何通道失败绝不向上抛异常。"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx


class Notifier:
    """通知出口：控制台 + Webhook 双通道，Fail-Safe 设计。"""

    def __init__(
        self,
        notifier_settings: Any = None,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float = 5.0,
    ) -> None:
        if notifier_settings is None:
            from src.core.registry import load_settings
            notifier_settings = load_settings().notifier
        elif hasattr(notifier_settings, "notifier"):
            notifier_settings = notifier_settings.notifier

        self._enabled = notifier_settings.enabled
        self._console = notifier_settings.console
        self._webhook_env_var = notifier_settings.webhook_env_var
        self._transport = transport
        self._timeout = timeout_seconds
        self._client: httpx.Client | None = None

    def __enter__(self) -> "Notifier":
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
        kwargs: dict[str, Any] = {}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        self._client = httpx.Client(**kwargs)
        return self._client

    def notify(
        self,
        title: str,
        message: str,
        *,
        level: str = "INFO",
        site: str | None = None,
    ) -> bool:
        """发送通知。返回 True 表示至少一个通道送达。"""
        if not self._enabled:
            return False

        delivered = False

        # ── 控制台通道 ──
        if self._console:
            self._console_notify(title, message, level, site)
            delivered = True

        # ── Webhook 通道 ──
        webhook_url = os.environ.get(self._webhook_env_var, "")
        if webhook_url:
            try:
                self._webhook_notify(webhook_url, title, message, level, site)
                delivered = True
            except Exception as exc:
                # 仅打印目标域名与错误摘要，严禁泄露完整 URL（含 Token）
                from urllib.parse import urlparse as _up
                parsed = _up(webhook_url)
                domain = parsed.hostname or "unknown"
                print(f"[Notifier] Webhook 发送失败 ({domain}): {type(exc).__name__}", file=sys.stderr)

        return delivered

    def _console_notify(self, title: str, message: str, level: str, site: str | None) -> None:
        """控制台输出，Windows UTF-8 容错。"""
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        site_part = f" [{site}]" if site else ""
        line = f"[{ts}] {level}{site_part} {title}: {message}"
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:
            pass
        print(line)

    def _webhook_notify(
        self, url: str, title: str, message: str, level: str, site: str | None
    ) -> None:
        """Webhook POST JSON。"""
        payload = {
            "title": title,
            "message": message,
            "level": level,
            "site": site,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        client = self._ensure_client()
        resp = client.post(
            url,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=self._timeout,
        )
        if not 200 <= resp.status_code < 300:
            raise RuntimeError(f"Webhook 返回 HTTP {resp.status_code}")