# test_validator.py — 数据安检离线单测（无联网、无文件 IO）
"""覆盖：正常批次通过、单条异常拦截、整批裁决、重复键告警、条数骤降告警。"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from src.core.contracts import DataRecord, SiteConfig
from src.core.validator import ValidationResult, validate_records


@pytest.fixture
def config() -> SiteConfig:
    """标准站点配置：min_expected_records=3。"""
    return SiteConfig(name="poe_ninja", min_expected_records=3)


def _make_record(**overrides) -> DataRecord:
    """快速构造合法 DataRecord，支持字段覆盖。"""
    defaults = dict(
        site="poe_ninja",
        category="Currency",
        item_key="mirror",
        item_name="Mirror of Kalandra",
        value=500.0,
        unit="chaos",
        collected_at=datetime(2025, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
        extra={"league": "Standard"},
    )
    defaults.update(overrides)
    return DataRecord(**defaults)


class TestHappyPath:
    """正常批次：全部通过。"""

    def test_all_valid(self, config):
        records = [_make_record(item_key=f"item_{i}") for i in range(5)]
        result = validate_records(records, config)
        assert result.is_valid
        assert result.rejected_count == 0
        assert len(result.valid_records) == 5
        assert result.errors == []
        assert result.warnings == []


class TestSingleRecordRejection:
    """单条异常被准确拦截。"""

    def test_value_bool_rejected(self, config):
        records = [_make_record(value=True)]
        result = validate_records(records, config)
        assert not result.is_valid
        assert result.rejected_count == 1

    def test_value_nan_rejected(self, config):
        records = [_make_record(value=float("nan"))]
        result = validate_records(records, config)
        assert not result.is_valid
        assert result.rejected_count == 1

    def test_value_inf_rejected(self, config):
        records = [_make_record(value=float("inf"))]
        result = validate_records(records, config)
        assert not result.is_valid
        assert result.rejected_count == 1

    def test_empty_item_key_rejected(self, config):
        records = [_make_record(item_key="  ")]
        result = validate_records(records, config)
        assert not result.is_valid
        assert result.rejected_count == 1

    def test_naive_datetime_rejected(self, config):
        naive = datetime(2025, 1, 1)
        records = [_make_record(collected_at=naive)]
        result = validate_records(records, config)
        assert not result.is_valid
        assert result.rejected_count == 1

    def test_site_mismatch_rejected(self, config):
        records = [_make_record(site="other_site")]
        result = validate_records(records, config)
        assert not result.is_valid
        assert result.rejected_count == 1

    def test_non_serializable_extra_rejected(self, config):
        records = [_make_record(extra={"bad": Decimal("1.0")})]
        result = validate_records(records, config)
        assert not result.is_valid
        assert result.rejected_count == 1

    def test_non_datarecord_rejected(self, config):
        result = validate_records(["not a record"], config)
        assert not result.is_valid
        assert result.rejected_count == 1


class TestBatchVerdict:
    """整批裁决：部分放行 vs 整批拦截。"""

    def test_partial_pass_below_ratio(self, config):
        """3 条中 1 条坏：占比 33% > 20% → 整批拦截。"""
        records = [
            _make_record(item_key="a"),
            _make_record(item_key="b"),
            _make_record(item_key="  "),  # bad
        ]
        result = validate_records(records, config, max_rejected_ratio=0.5)
        assert not result.is_valid
        assert result.rejected_count == 1

    def test_partial_pass_above_ratio_allowed(self, config):
        """5 条中 1 条坏：占比 20% = 阈值 → 放行。"""
        records = [
            _make_record(item_key="a"),
            _make_record(item_key="b"),
            _make_record(item_key="c"),
            _make_record(item_key="d"),
            _make_record(item_key="  "),  # bad
        ]
        result = validate_records(records, config, max_rejected_ratio=0.25)
        assert result.is_valid
        assert len(result.valid_records) == 4

    def test_min_expected_not_met(self, config):
        """有效条数 < min_expected_records → 拦截。"""
        records = [_make_record(item_key="only_one")]
        result = validate_records(records, config)
        assert not result.is_valid
        assert len(result.valid_records) == 1


class TestSoftWarnings:
    """软告警不阻断入库。"""

    def test_duplicate_warning(self, config):
        records = [
            _make_record(item_key="dup"),
            _make_record(item_key="dup"),
            _make_record(item_key="unique"),
        ]
        result = validate_records(records, config)
        assert result.is_valid
        assert any("重复键" in w for w in result.warnings)

    def test_sharp_drop_warning(self, config):
        """上次 100 条，本次 30 条（< 50%）且仍 ≥ min → 告警。"""
        records = [_make_record(item_key=f"item_{i}") for i in range(30)]
        result = validate_records(records, config, previous_count=100)
        assert result.is_valid
        assert any("骤降" in w for w in result.warnings)

    def test_no_drop_warning_when_above_threshold(self, config):
        """上次 10 条，本次 8 条（≥ 50%）→ 无告警。"""
        records = [_make_record(item_key=f"item_{i}") for i in range(8)]
        result = validate_records(records, config, previous_count=10)
        assert result.is_valid
        assert not any("骤降" in w for w in result.warnings)