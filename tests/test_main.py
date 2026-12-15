# test_main.py — CLI 入口离线单测
"""覆盖 .env 解析、参数校验、--list 与 --once --dry-run 闭环。"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from src.main import load_dotenv_file, main


class TestLoadDotenv:
    """轻量 .env 解析。"""

    def test_parse_basic(self, tmp_path, monkeypatch):
        env_file = tmp_path / ".env"
        env_file.write_text(
            '# 注释行\nKEY1=value1\nKEY2="quoted value"\nKEY3=\n',
            encoding="utf-8",
        )
        monkeypatch.delenv("KEY1", raising=False)
        monkeypatch.delenv("KEY2", raising=False)
        load_dotenv_file(env_file)
        assert os.environ["KEY1"] == "value1"
        assert os.environ["KEY2"] == "quoted value"

    def test_does_not_override_existing(self, tmp_path, monkeypatch):
        env_file = tmp_path / ".env"
        env_file.write_text("EXISTING_KEY=from_env\nNEW_KEY=new_value\n", encoding="utf-8")
        monkeypatch.setenv("EXISTING_KEY", "original_value")
        load_dotenv_file(env_file)
        assert os.environ["EXISTING_KEY"] == "original_value"
        assert os.environ["NEW_KEY"] == "new_value"

    def test_file_missing_silent(self, tmp_path):
        load_dotenv_file(tmp_path / "nonexistent.env")

    def test_single_quotes(self, tmp_path, monkeypatch):
        env_file = tmp_path / ".env"
        env_file.write_text("KEY='single quoted'\n", encoding="utf-8")
        monkeypatch.delenv("KEY", raising=False)
        load_dotenv_file(env_file)
        assert os.environ["KEY"] == "single quoted"
class TestArgValidation:
    """非法参数组合拦截。"""

    def test_no_action_exits(self):
        with pytest.raises(SystemExit):
            main([])

    def test_loop_with_force_rejected(self):
        ret = main(["--loop", "--force"])
        assert ret != 0

    def test_dry_run_without_once_rejected(self):
        with pytest.raises(SystemExit):
            main(["--dry-run"])

    def test_force_without_once_rejected(self):
        with pytest.raises(SystemExit):
            main(["--force"])


class TestListAndOnce:
    """--list 与 --once --dry-run 闭环。"""

    def test_list_with_sites(self, tmp_path):
        from src.core.contracts import SiteConfig
        configs = {
            "fake_site": SiteConfig(name="fake_site", enabled=True, interval_seconds=60),
            "disabled_site": SiteConfig(name="disabled_site", enabled=False, interval_seconds=120),
        }
        with patch("src.main.load_settings") as mock_settings, \
             patch("src.main.load_site_configs", return_value=configs), \
             patch("src.main.discover_plugins", return_value={}), \
             patch("src.main.Storage") as mock_storage_cls:
            mock_settings.return_value = _make_app_settings(tmp_path)
            mock_storage_cls.return_value.__enter__ = lambda s: s
            mock_storage_cls.return_value.__exit__ = lambda s, *a: None
            mock_storage_cls.return_value.get_site_state.return_value = None
            ret = main(["--list"])
            assert ret == 0

    def test_once_dry_run_with_fake_plugin(self, tmp_path):
        from src.core.contracts import DataRecord, SiteConfig, SitePlugin
        from datetime import datetime, timezone

        class FakePlugin(SitePlugin):
            site_name = "fake_site"
            def fetch_raw(self, client, config):
                return {"data": True}
            def parse(self, raw_data, config):
                return [DataRecord(
                    site=config.name, category="Test", item_key="k1",
                    item_name="Item 1", value=100.0, unit="chaos",
                    collected_at=datetime.now(timezone.utc),
                )]

        config = SiteConfig(name="fake_site", enabled=True, interval_seconds=60, min_expected_records=1)
        configs = {"fake_site": config}
        plugins = {"fake_site": FakePlugin}

        with patch("src.main.load_settings") as mock_settings, \
             patch("src.main.load_site_configs", return_value=configs), \
             patch("src.main.discover_plugins", return_value=plugins), \
             patch("src.main.Storage") as mock_storage_cls, \
             patch("src.main.SafeHttpClient") as mock_http_cls, \
             patch("src.main.Notifier") as mock_notifier_cls:
            mock_settings.return_value = _make_app_settings(tmp_path)
            mock_storage = mock_storage_cls.return_value
            mock_storage.__enter__ = lambda s: s
            mock_storage.__exit__ = lambda s, *a: None
            mock_storage.get_site_state.return_value = None
            mock_http = mock_http_cls.return_value
            mock_http.__enter__ = lambda s: s
            mock_http.__exit__ = lambda s, *a: None
            mock_http.for_site.return_value.get_json.return_value = {"ok": True}
            mock_http.for_site.return_value.get_text.return_value = "ok"
            mock_notifier = mock_notifier_cls.return_value
            mock_notifier.__enter__ = lambda s: s
            mock_notifier.__exit__ = lambda s, *a: None
            ret = main(["--once", "--dry-run", "--site", "fake_site"])
            assert ret == 0


def _make_app_settings(tmp_path):
    from src.core.registry import (
        AppSettings, StorageSettings, HttpSettings,
        LoggingSettings, NotifierSettings, SchedulerSettings,
    )
    return AppSettings(
        storage=StorageSettings(db_path=str(tmp_path / "test.db"), busy_timeout_ms=5000),
        http=HttpSettings(),
        logging=LoggingSettings(level="INFO", log_file=str(tmp_path / "test.log"), max_bytes=1000, backup_count=1),
        notifier=NotifierSettings(enabled=False, console=False),
        scheduler=SchedulerSettings(tick_seconds=1),
    )