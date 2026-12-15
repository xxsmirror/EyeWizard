# test_contracts.py — 通用契约验收（自动覆盖未来所有插件）
"""发现全部插件并逐一验收：实例化、site_name 注册、方法齐备。"""

from __future__ import annotations

import pytest

from src.core.contracts import SitePlugin
from src.core.registry import discover_plugins, load_site_configs


@pytest.fixture(scope="module")
def plugins() -> dict[str, type[SitePlugin]]:
    return discover_plugins()


@pytest.fixture(scope="module")
def configs() -> dict[str, object]:
    return load_site_configs()


def test_discover_at_least_one_plugin(plugins):
    assert len(plugins) >= 1, "至少应发现 1 个插件"


def test_template_not_registered(plugins):
    """黄金样板文件以下划线开头，不得被注册为插件。"""
    assert "_template" not in plugins


def test_all_plugins_are_concrete_subclasses(plugins):
    for cls in plugins.values():
        assert issubclass(cls, SitePlugin) and cls is not SitePlugin


def test_all_plugins_instantiable(plugins):
    for cls in plugins.values():
        assert isinstance(cls(), SitePlugin), f"{cls.__name__} 无法无参实例化"


def test_site_name_registered_in_yaml(plugins, configs):
    for cls in plugins.values():
        instance = cls()
        assert instance.site_name, "site_name 不能为空"
        assert instance.site_name in configs, (
            f"{instance.site_name} 未在 sites.yaml 中注册"
        )
        assert configs[instance.site_name].name == instance.site_name


def test_plugins_have_required_methods(plugins):
    for cls in plugins.values():
        instance = cls()
        assert callable(getattr(instance, "fetch_raw", None)), "缺少 fetch_raw"
        assert callable(getattr(instance, "parse", None)), "缺少 parse"