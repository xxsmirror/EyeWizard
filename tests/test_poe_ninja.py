# test_poe_ninja.py — 忍者网离线单测（严禁真实联网）
"""覆盖：fetch_raw 参数拼接、parse 字段映射、脏数据防御、底座安检。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.core.contracts import DataRecord, SiteConfig
from src.core.validator import validate_records
from src.sites.poe_ninja import PoeNinjaPlugin

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
FIXTURE_PATH = _PROJECT_ROOT / "tests" / "fixtures" / "poe_ninja_currency.json"

ENDPOINT = "https://poe.ninja/poe2/api/economy/exchange/current/overview"


@pytest.fixture
def sample_json() -> dict:
    """读取 tests/fixtures 迷你样本（脱敏，1~2KB）。"""
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def config() -> SiteConfig:
    return SiteConfig(
        name="poe_ninja",
        enabled=True,
        min_expected_records=1,  # 迷你样本放宽基线
        params={
            "endpoint_url": ENDPOINT,
            "league": "Conquerors of Wraeclast",
            "overview_types": ["Currency"],
        },
    )


class _FakeClient:
    """假 HTTP 客户端：记录请求 URL 与 params，不发起真实网络。"""

    def __init__(self, payload: Any = None):
        self.captured_url = ""
        self.captured_params: dict[str, Any] = {}
        self.payload = {} if payload is None else payload

    def get_json(self, url, *, params=None, headers=None):
        self.captured_url = url
        self.captured_params = params or {}
        return self.payload

    def get_text(self, url, *, params=None, headers=None):
        return ""


class TestFetchRaw:
    """fetch_raw 的 URL 与 params 拼接（不联网）。"""

    def test_url_and_params(self, config):
        client = _FakeClient({"ok": True})
        plugin = PoeNinjaPlugin()
        result = plugin.fetch_raw(client, config)

        assert client.captured_url == ENDPOINT
        assert client.captured_params == {
            "league": "Conquerors of Wraeclast",
            "type": "Currency",
        }
        # 返回 {overview_type: 原始JSON}
        assert result == {"Currency": {"ok": True}}

    def test_missing_endpoint_url_raises(self):
        plugin = PoeNinjaPlugin()
        with pytest.raises(ValueError, match="endpoint_url"):
            plugin.fetch_raw(_FakeClient(), SiteConfig(name="poe_ninja", params={}))

    def test_missing_league_raises(self):
        plugin = PoeNinjaPlugin()
        params = {"endpoint_url": ENDPOINT, "overview_types": ["Currency"]}
        with pytest.raises(ValueError, match="league"):
            plugin.fetch_raw(_FakeClient(), SiteConfig(name="poe_ninja", params=params))

    def test_missing_overview_types_raises(self):
        plugin = PoeNinjaPlugin()
        params = {"endpoint_url": ENDPOINT, "league": "Standard"}
        with pytest.raises(ValueError, match="overview_types"):
            plugin.fetch_raw(_FakeClient(), SiteConfig(name="poe_ninja", params=params))


class TestParse:
    """parse 离线解析（读取 fixture 样本）。"""

    def test_parse_returns_records(self, sample_json, config):
        records = PoeNinjaPlugin().parse(sample_json, config)
        assert len(records) > 0
        assert all(isinstance(r, DataRecord) for r in records)

    def test_record_fields(self, sample_json, config):
        first = PoeNinjaPlugin().parse(sample_json, config)[0]
        assert first.site == "poe_ninja"
        assert first.category == "Currency"
        assert first.item_key in ("alch", "exalted", "divine", "chaos")
        assert first.item_name != ""
        assert isinstance(first.value, float)
        assert first.unit != ""
        assert first.collected_at.tzinfo is not None
        assert isinstance(first.extra, dict)
        assert "volume" in first.extra
        assert "change_percent" in first.extra

    def test_unit_is_primary_currency(self, sample_json, config):
        """unit 应取计价基准货币（primary=divine）的展示名。"""
        records = PoeNinjaPlugin().parse(sample_json, config)
        assert records, "样本应至少产出 1 条记录"
        assert all(r.unit == "Divine Orb" for r in records)

    def test_expected_keys_and_values(self, sample_json, config):
        """对照真实样本结构断言：alch 与 exalted 有 line，应产出对应记录。"""
        records = PoeNinjaPlugin().parse(sample_json, config)
        by_key = {r.item_key: r for r in records}
        assert set(by_key) == {"alch", "exalted"}
        assert by_key["alch"].item_name == "Orb of Alchemy"
        assert by_key["alch"].value == pytest.approx(0.01058)
        assert by_key["exalted"].item_name == "Exalted Orb"
        assert by_key["exalted"].value == pytest.approx(0.006843)
        assert by_key["alch"].extra["change_percent"] == pytest.approx(285.3)
        assert by_key["exalted"].extra["change_percent"] == pytest.approx(-70.75)

    def test_missing_price_skipped(self, config):
        """价格为 null 的脏条目应被跳过，不拖垮整体解析。"""
        raw = {
            "core": {
                "items": [{"id": "x", "name": "X", "category": "Currency"}],
                "primary": "divine",
            },
            "lines": [{"id": "x", "primaryValue": None}],
        }
        assert PoeNinjaPlugin().parse(raw, config) == []

    def test_non_dict_input(self, config):
        plugin = PoeNinjaPlugin()
        assert plugin.parse(None, config) == []
        assert plugin.parse("not a dict", config) == []
        assert plugin.parse([], config) == []


class TestValidate:
    """parse 产物过底座安检validate_records。"""

    def test_records_pass_validation(self, sample_json, config):
        records = PoeNinjaPlugin().parse(sample_json, config)
        # validate_records 通过时不抛异常即视为安检通过
        validate_records(records, config)