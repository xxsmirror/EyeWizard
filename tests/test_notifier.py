# test_notifier.py — 通知出口离线单测（MockTransport + monkeypatch）
"""覆盖：控制台模式、Webhook 发送、Webhook 失败不崩溃、enabled=False 静默。"""

from __future__ import annotations

import io
import sys
from typing import Any

import httpx
import pytest

from src.core.notifier import Notifier
from src.core.registry import NotifierSettings


def _make_settings(**overrides) -> NotifierSettings:
    defaults = dict(enabled=True, console=True, webhook_env_var="EYEWIZARD_WEBHOOK_URL")
    defaults.update(overrides)
    return NotifierSettings(**defaults)


@pytest.fixture
def stdout_capture(capsys):
    """捕获 stdout。"""
    return capsys


class TestConsoleOnly:
    """仅控制台模式正常工作。"""

    def test_console_output(self, stdout_capture):
        settings = _make_settings(enabled=True, console=True)
        n = Notifier(settings)
        result = n.notify("测试标题", "测试消息", level="WARNING", site="poe_ninja")
        assert result is True
        captured = stdout_capture.readouterr()
        assert "测试标题" in captured.out
        assert "测试消息" in captured.out
        assert "WARNING" in captured.out
        assert "poe_ninja" in captured.out

    def test_console_no_site(self, stdout_capture):
        settings = _make_settings(enabled=True, console=True)
        n = Notifier(settings)
        n.notify("标题", "消息")
        captured = stdout_capture.readouterr()
        assert "标题" in captured.out
        assert "消息" in captured.out


class TestWebhookChannel:
    """Webhook 通道：正常发送 + 失败不崩溃。"""

    def test_webhook_sent(self, monkeypatch):
        monkeypatch.setenv("EYEWIZARD_WEBHOOK_URL", "https://hooks.example.com/notify")
        captured: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = request.read().decode()
            captured["headers"] = dict(request.headers)
            return httpx.Response(200)

        transport = httpx.MockTransport(handler)
        settings = _make_settings(enabled=True, console=False)
        n = Notifier(settings, transport=transport)
        result = n.notify("告警", "数据异常", level="ERROR", site="poe_ninja")
        assert result is True
        # httpx 默认 ensure_ascii=True，中文会转义；验证关键字段存在
        import json
        body = json.loads(captured["body"])
        assert body["title"] == "告警"
        assert body["level"] == "ERROR"
        assert body["site"] == "poe_ninja"
        assert "timestamp" in body

    def test_webhook_500_no_crash(self, monkeypatch, capsys):
        monkeypatch.setenv("EYEWIZARD_WEBHOOK_URL", "https://token123@hooks.example.com/notify")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500)

        transport = httpx.MockTransport(handler)
        settings = _make_settings(enabled=True, console=True)
        n = Notifier(settings, transport=transport)
        # 不应抛异常
        result = n.notify("告警", "测试", level="INFO")
        # 控制台通道成功所以返回 True
        assert result is True
        # stderr 不含完整 URL
        captured = capsys.readouterr()
        combined = captured.out + captured.err
        assert "token123" not in combined
        assert "https://token123@hooks.example.com" not in combined

    def test_webhook_connect_error_no_crash(self, monkeypatch, capsys):
        monkeypatch.setenv("EYEWIZARD_WEBHOOK_URL", "https://secret@hooks.example.com/x")

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        transport = httpx.MockTransport(handler)
        settings = _make_settings(enabled=True, console=False)
        n = Notifier(settings, transport=transport)
        result = n.notify("告警", "测试")
        assert result is False  # 无通道送达
        captured = capsys.readouterr()
        combined = captured.out + captured.err
        assert "secret" not in combined

    def test_webhook_url_not_in_output(self, monkeypatch, capsys):
        """确保日志中不出现完整 URL（含 Token）。"""
        monkeypatch.setenv("EYEWIZARD_WEBHOOK_URL", "https://mytoken@hooks.example.com/api")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500)

        transport = httpx.MockTransport(handler)
        settings = _make_settings(enabled=True, console=True)
        n = Notifier(settings, transport=transport)
        n.notify("标题", "消息")
        captured = capsys.readouterr()
        combined = captured.out + captured.err
        assert "mytoken" not in combined
        assert "https://mytoken@hooks.example.com/api" not in combined


class TestDisabled:
    """enabled=False 时彻底静默。"""

    def test_disabled_returns_false(self, capsys):
        settings = _make_settings(enabled=False, console=True)
        n = Notifier(settings)
        result = n.notify("标题", "消息")
        assert result is False
        captured = capsys.readouterr()
        assert captured.out == ""