# validator.py — 数据安检与失效监控（无状态纯函数）
"""逐条体检 + 整批裁决：拦截脏数据、产出结构化校验结果。"""

from __future__ import annotations

import math
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.core.contracts import DataRecord, SiteConfig


@dataclass(slots=True)
class ValidationResult:
    """校验结果：is_valid 为准，errors/warnings 供人工排查。"""
    is_valid: bool = True
    valid_records: list[DataRecord] = field(default_factory=list)
    rejected_count: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _validate_single(
    rec: Any,
    config: SiteConfig,
) -> tuple[bool, str | None]:
    """逐条体检，返回 (是否通过, 错误原因)。"""
    if not isinstance(rec, DataRecord):
        return False, "非 DataRecord 实例"

    if rec.site != config.name:
        return False, f"site 不匹配（期望 '{config.name}'，实际 '{rec.site}'）"

    for label, val in (
        ("site", rec.site),
        ("category", rec.category),
        ("item_key", rec.item_key),
        ("item_name", rec.item_name),
        ("unit", rec.unit),
    ):
        if not isinstance(val, str) or not val.strip():
            return False, f"{label} 为空或非字符串"

    value = rec.value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False, f"value 类型非法（type={type(value).__name__}）"
    if not math.isfinite(value):
        return False, "value 非有限数（NaN / Inf）"

    if rec.collected_at.tzinfo is None:
        return False, "collected_at 缺少 tzinfo（裸时间）"

    if not isinstance(rec.extra, dict):
        return False, "extra 不是 dict"
    try:
        json.dumps(rec.extra, ensure_ascii=False)
    except (TypeError, ValueError):
        return False, "extra 无法 JSON 序列化"

    return True, None


def validate_records(
    records: list[DataRecord],
    config: SiteConfig,
    *,
    previous_count: int | None = None,
    max_rejected_ratio: float = 0.2,
) -> ValidationResult:
    """主校验入口：逐条体检 → 整批裁决 → 软告警。"""
    result = ValidationResult()

    valid: list[DataRecord] = []
    key_counts: dict[tuple[str, str], int] = {}

    for idx, rec in enumerate(records):
        ok, reason = _validate_single(rec, config)
        if not ok:
            result.rejected_count += 1
            if len(result.errors) < 10:
                result.errors.append(f"[{idx}] {reason}")
        else:
            valid.append(rec)
            key = (rec.category, rec.item_key)
            key_counts[key] = key_counts.get(key, 0) + 1

    result.valid_records = valid

    # ── 硬底线：有效条数不足 ──
    if len(valid) < config.min_expected_records:
        result.is_valid = False
        result.errors.append(
            f"有效记录数 {len(valid)} < 最低预期 {config.min_expected_records}"
        )

    # ── 硬底线：脏数据占比过高 ──
    total = len(records)
    if total > 0 and result.rejected_count / total > max_rejected_ratio:
        result.is_valid = False
        ratio = result.rejected_count / total
        result.errors.append(
            f"脏数据占比 {ratio:.0%} > 阈值 {max_rejected_ratio:.0%}"
        )

    # ── 软告警 1：重复 (category, item_key) ──
    dup_keys = [k for k, c in key_counts.items() if c > 1]
    if dup_keys:
        result.warnings.append(
            f"存在重复键: {[f'{k[0]}:{k[1]}' for k in dup_keys]}"
        )

    # ── 软告警 2：条数骤降 ──
    if previous_count is not None and previous_count > 0:
        if len(valid) < previous_count * 0.5 and len(valid) >= config.min_expected_records:
            result.warnings.append(
                f"记录数骤降：本次 {len(valid)} < 上次 {previous_count} × 50%"
            )

    return result