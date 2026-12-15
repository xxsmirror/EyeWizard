# test_poe_ninja.py — 忍者网离线解析单测
"""覆盖：parse 正常解析、空数据容错、字段映射正确性。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.core.contracts import DataRecord, SiteConfig
from src.sites.poe_ninja import PoeNinjaPlugin

# 基于 __file__ 锚定项目根
_PROJECT_ROOT = Path(__file__).resolve().parent.parent

FIXTURE_PATH = _PROJECT_ROOT / "workspace" / "clean" / "poe_ninja_currency.json"


@pytest.fixture
def sample_json() -> dict:
    """从 clean 样本加载真实 JSON。"""
    if not FIXTURE_PATH.exists():
        pytest.skip("样本文件不存在，请先运行 fetch_sample + slim_json")
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def config() -> SiteConfig:
    return SiteConfig(
        name="poe_ninja",
        enabled=True,
        min_expected_records=5,
        params={
            "base_url": "https://poe.ninja/poe2/api/economy/exchange/current/overview",
            "league": "Conquerors of Wraeclast",
            "type": "Currency",
        },
    )


class TestParse:
    """parse 方法离线解析测试。"""

    def test_parse_returns_records(self, sample_json, config):
        plugin = PoeNinjaPlugin()
        records = plugin.parse(sample_json, config)
        assert len(records) > 0
        assert all(isinstance(r, DataRecord) for r in records)

    def test_record_fields(self, sample_json, config):
        plugin = PoeNinjaPlugin()
        records = plugin.parse(sample_json, config)
        # 验证第一条记录
        first = records[0]
        assert first.site == "poe_ninja"
        assert first.category == "Currency"
        assert first.item_key in ("divine", "exalted", "chaos", "alch", "annul")
        assert first.item_name != ""
        assert isinstance(first.value, float)
        assert first.unit != ""
        assert first.collected_at.tzinfo is not None
        assert isinstance(first.extra, dict)
        assert "volume" in first.extra
        assert "change_percent" in first.extra

    def test_divine_is_base(self, sample_json, config):
        """基准货币的 primaryValue 应为 1.0（若该货币有 line 数据）。"""
        plugin = PoeNinjaPlugin()
        records = plugin.parse(sample_json, config)
        # 查找 primaryValue == 1.0 的记录（基准货币）
        base_records = [r for r in records if r.value == 1.0]
        if base_records:
            assert base_records[0].item_key == "divine"

    def test_extra_has_sparkline_data(self, sample_json, config):
        plugin = PoeNinjaPlugin()
        records = plugin.parse(sample_json, config)
        for r in records:
            assert "change_percent" in r.extra
            assert "max_volume_currency" in r.extra
            assert "max_volume_rate" in r.extra

    def test_empty_dict_returns_empty(self, config):
        plugin = PoeNinjaPlugin()
        assert plugin.parse({}, config) == []

    def test_non_dict_returns_empty(self, config):
        plugin = PoeNinjaPlugin()
        assert plugin.parse("not a dict", config) == []
        assert plugin.parse(None, config) == []
        assert plugin.parse([], config) == []

    def test_missing_lines_skips_items(self, config):
        """items 存在但 lines 为空 → 无记录返回。"""
        raw = {"core": {"items": [{"id": "x", "name": "X", "category": "C"}], "primary": "x"}}
        plugin = PoeNinjaPlugin()
        assert plugin.parse(raw, config) == []


class TestFetchRaw:
    """fetch_raw URL 构造测试（不联网）。"""

    def test_url_construction(self, config):
        client = _FakeClient()
        plugin = PoeNinjaPlugin()
        plugin.fetch_raw(client, config)
        url = client.captured_url
        assert "poe.ninja" in url
        assert "Conquerors+of+Wraeclast" in url or "Conquerors" in url
        assert "Currency" in url

    def test_url_with_custom_params(self):
        custom_config = SiteConfig(
            name="poe_ninja",
            params={
                "base_url": "https://poe.ninja/poe2/api/economy/exchange/current/overview",
                "league": "MyLeague",
                "type": "Fragment",
            },
        )
        client = _FakeClient()
        plugin = PoeNinjaPlugin()
        plugin.fetch_raw(client, custom_config)
        url = client.captured_url
        assert "MyLeague" in url
        assert "Fragment" in url


class _FakeClient:
    """假 HTTP 客户端，记录请求 URL。"""
    def __init__(self):
        self.captured_url = ""
    def get_json(self, url, *, params=None, headers=None):
        self.captured_url = url
        return {}
    def get_text(self, url, *, params=None, headers=None):
        self.captured_url = url
        return ""