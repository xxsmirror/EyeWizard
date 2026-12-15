# test_registry.py — Phase 3A 配置加载与插件发现离线单测
"""覆盖：① 全局 settings.yaml 加载；② sites.yaml 严格校验；
       ③ 插件自动发现（含下划线跳过、空文件跳过、重名报错）。"""

from __future__ import annotations

import textwrap
import warnings
from pathlib import Path

import pytest

from src.core.registry import (
    AppSettings,
    discover_plugins,
    load_settings,
    load_site_configs,
    resolve_enabled_sites,
)


@pytest.fixture
def project_root() -> Path:
    """返回项目根目录。"""
    return Path(__file__).resolve().parent.parent


class TestSettingsLoading:
    """验证 settings.yaml 与 sites.yaml 能正确加载。"""

    def test_load_real_settings(self, project_root):
        settings = load_settings(project_root / "config" / "settings.yaml")
        assert isinstance(settings, AppSettings)
        assert settings.storage.db_path == "data/eyewizard.db"
        assert settings.http.max_retries == 2
        assert settings.logging.level == "INFO"
        assert settings.notifier.enabled is True
        assert settings.scheduler.tick_seconds == 10

    def test_load_real_sites(self, project_root):
        from src.core.contracts import SiteConfig
        configs = load_site_configs(project_root / "config" / "sites.yaml")
        assert "poe_ninja" in configs
        cfg = configs["poe_ninja"]
        assert isinstance(cfg, SiteConfig)
        assert cfg.name == "poe_ninja"
        assert cfg.enabled is True
        assert cfg.interval_seconds == 900
        assert cfg.min_expected_records == 20
        assert cfg.params["league"] == "Conquerors of Wraeclast"
        assert cfg.params["overview_types"] == ["Currency"]
        assert cfg.params["endpoint_url"].endswith("/economy/exchange/current/overview")


class TestSiteConfigValidation:
    """验证未知字段名和非法类型都能正确抛出 ValueError。"""

    def test_unknown_field_raises_valueerror(self, tmp_path):
        bad_yaml = textwrap.dedent("""\
            sites:
              test_site:
                enabled: true
                unknown_field: true
        """)
        bad_file = tmp_path / "sites.yaml"
        bad_file.write_text(bad_yaml, encoding="utf-8")
        with pytest.raises(ValueError, match="未知字段"):
            load_site_configs(bad_file)

    def test_non_dict_site_raises_valueerror(self, tmp_path):
        bad_yaml = textwrap.dedent("""\
            sites:
              broken_site: "not a dict"
        """)
        bad_file = tmp_path / "sites.yaml"
        bad_file.write_text(bad_yaml, encoding="utf-8")
        with pytest.raises(ValueError, match="必须是字典"):
            load_site_configs(bad_file)

    def test_valid_config_passes(self, tmp_path):
        good_yaml = textwrap.dedent("""\
            sites:
              my_site:
                enabled: false
                interval_seconds: 300
                cookie_file: null
        """)
        good_file = tmp_path / "sites.yaml"
        good_file.write_text(good_yaml, encoding="utf-8")
        configs = load_site_configs(good_file)
        assert "my_site" in configs
        assert configs["my_site"].interval_seconds == 300


class TestPluginDiscovery:
    """验证插件自动发现的各种边界场景。"""

    @staticmethod
    def _make_plugin_file(path: Path, site_name: str) -> None:
        """生成一个合法的单文件插件（具体子类）。"""
        cls_name = site_name.replace("-", "_").title().replace("_", "")
        code = textwrap.dedent(f"""\
            from src.core.contracts import SitePlugin

            class {cls_name}Plugin(SitePlugin):
                site_name = "{site_name}"

                def fetch_raw(self, client, config):
                    ...

                def parse(self, raw_data, config):
                    ...
        """)
        path.write_text(code, encoding="utf-8")

    def test_discover_valid_plugin(self, tmp_path):
        self._make_plugin_file(tmp_path / "alpha.py", "alpha")
        plugins = discover_plugins(tmp_path)
        assert "alpha" in plugins

    def test_ignore_underscore_prefixed(self, tmp_path):
        self._make_plugin_file(tmp_path / "_ignored.py", "ignored")
        plugins = discover_plugins(tmp_path)
        assert "ignored" not in plugins

    def test_skip_empty_placeholder(self, tmp_path):
        (tmp_path / "placeholder.py").write_text("# empty", encoding="utf-8")
        plugins = discover_plugins(tmp_path)
        assert len(plugins) == 0

    def test_subpackage_plugin(self, tmp_path):
        pkg = tmp_path / "beta"
        pkg.mkdir()
        code = textwrap.dedent("""\
            from src.core.contracts import SitePlugin

            class BetaPlugin(SitePlugin):
                site_name = "beta"

                def fetch_raw(self, client, config):
                    ...

                def parse(self, raw_data, config):
                    ...
        """)
        (pkg / "__init__.py").write_text(code, encoding="utf-8")
        plugins = discover_plugins(tmp_path)
        assert "beta" in plugins

    def test_duplicate_site_name_raises(self, tmp_path):
        self._make_plugin_file(tmp_path / "dup_a.py", "duplicate")
        self._make_plugin_file(tmp_path / "dup_b.py", "duplicate")
        with pytest.raises(ValueError, match="重复的 site_name"):
            discover_plugins(tmp_path)

    def test_resolve_enabled_sites_warns_missing(self, tmp_path):
        from src.core.contracts import SiteConfig
        configs = {
            "missing_site": SiteConfig(name="missing_site", enabled=True),
            "disabled_site": SiteConfig(name="disabled_site", enabled=False),
        }
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            result = resolve_enabled_sites(configs=configs, plugins={})
        assert len(result) == 0
        assert len(w) == 1
        assert "missing_site" in str(w[0].message)