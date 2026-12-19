# poe_ninja.py — 忍者网 poe2 经济数据插头
"""fetch_raw: 请求 poe.ninja poe2 接口（exchange + stash 双接口）；
parse: 离线映射为 DataRecord 列表。"""

from __future__ import annotations

import sys
from typing import Any

from src.core.contracts import DataRecord, HttpClientProtocol, SiteConfig, SitePlugin


class PoeNinjaPlugin(SitePlugin):
    """poe.ninja poe2 经济数据插头（支持 exchange + stash 双接口）。"""

    site_name: str = "poe_ninja"

    def fetch_raw(self, client: HttpClientProtocol, config: SiteConfig) -> Any:
        """联网抓取：遍历 exchange_categories（交易所接口）与 stash_categories（传奇装备接口）。"""
        league = config.params.get("league")
        if not league:
            raise ValueError("config.params 缺少 league（赛季名）")

        # 向后兼容：exchange_categories → overview_types → categories → 默认 ["Currency"]
        exchange_categories = (
            config.params.get("exchange_categories")
            or config.params.get("overview_types")
            or config.params.get("categories")
            or ["Currency"]
        )
        stash_categories = config.params.get("stash_categories") or []

        exchange_endpoint = config.params.get("endpoint_url")
        stash_endpoint = config.params.get("stash_endpoint_url")

        raw: dict[str, Any] = {}

        # 交易所接口
        if exchange_endpoint:
            for cat in exchange_categories:
                raw[cat] = client.get_json(
                    exchange_endpoint, params={"league": league, "type": cat}
                )

        # 传奇装备接口
        if stash_endpoint and stash_categories:
            for cat in stash_categories:
                raw[cat] = client.get_json(
                    stash_endpoint, params={"league": league, "type": cat}
                )

        return raw

    def parse(self, raw_data: Any, config: SiteConfig) -> list[DataRecord]:
        """离线解析：{category: 原始JSON} → DataRecord 列表（纯函数，无任何 IO）。"""
        records: list[DataRecord] = []
        for category, payload in self._unwrap(raw_data, config):
            if not isinstance(payload, dict):
                continue
            if "items" in payload:
                # 交易所格式：含 core / items / lines（顶层有 items 数组）
                records.extend(self._parse_exchange(category, payload))
            elif "lines" in payload:
                # 传奇装备格式：含 lines（可能有 core 但无顶层 items 数组）
                records.extend(self._parse_stash(category, payload))
        return records

    @staticmethod
    def _unwrap(raw_data: Any, config: SiteConfig) -> list[tuple[str, dict]]:
        """归一化输入：兼容 fetch_raw 的包装结构与直接的原始 JSON。"""
        if not isinstance(raw_data, dict):
            return []

        # 判断是否为 fetch_raw 返回的包装结构 {category: 原始JSON}
        # 包装结构的值是含 core/lines 键的 dict
        has_nested = any(
            isinstance(v, dict) and ("core" in v or "lines" in v)
            for v in raw_data.values()
        )
        if has_nested:
            return [(str(k), v) for k, v in raw_data.items() if isinstance(v, dict)]

        # 直接原始 JSON（测试场景）
        exchange_cats = (
            config.params.get("exchange_categories")
            or config.params.get("overview_types")
            or ["Currency"]
        )
        stash_cats = config.params.get("stash_categories") or []

        if "items" in raw_data:
            cat = exchange_cats[0] if exchange_cats else "Currency"
        elif "lines" in raw_data:
            cat = stash_cats[0] if stash_cats else "Currency"
        else:
            return []
        return [(cat, raw_data)]

    @staticmethod
    def _parse_exchange(overview_type: str, payload: Any) -> list[DataRecord]:
        """解析交易所接口的单个分类 JSON 为 DataRecord 列表。"""
        if not isinstance(payload, dict):
            return []

        core = payload.get("core") or {}
        item_list: dict[str, dict] = {}
        # core.items 与顶层 items 可能重复，按 id 去重
        for item in core.get("items", []) + payload.get("items", []):
            if isinstance(item, dict) and item.get("id"):
                item_list.setdefault(str(item["id"]), item)

        line_map: dict[str, dict] = {}
        for line in payload.get("lines", []):
            if isinstance(line, dict) and line.get("id"):
                line_map[str(line["id"])] = line

        primary_id = str(core.get("primary", ""))
        # unit = 计价基准货币（primary）的可读展示名，如 "Divine Orb"
        unit = str(item_list.get(primary_id, {}).get("name", primary_id))

        records: list[DataRecord] = []
        for item_id, item in item_list.items():
            line = line_map.get(item_id)
            # 防御性跳过：缺 line 或价格为 null/非数值的脏数据，不让单条拖垮整体
            if line is None:
                continue
            value = line.get("primaryValue")
            if value is None or not isinstance(value, (int, float)):
                continue

            sparkline = line.get("sparkline") or {}
            records.append(
                DataRecord(
                    site="poe_ninja",
                    category=overview_type,
                    item_key=item_id,                          # 稳定唯一标识（货币 id）
                    item_name=str(item.get("name", item_id)),  # 可读展示名
                    value=float(value),                        # 核心基准价格（primary 计价）
                    unit=unit,
                    extra={                                    # 高价值精简辅助字段
                        "volume": float(line.get("volumePrimaryValue", 0.0) or 0.0),
                        "change_percent": float(sparkline.get("totalChange", 0.0) or 0.0),
                        "max_volume_currency": str(line.get("maxVolumeCurrency", "")),
                        "max_volume_rate": float(line.get("maxVolumeRate", 0.0) or 0.0),
                    },
                )
            )
        return records

    @staticmethod
    def _parse_stash(category: str, payload: Any) -> list[DataRecord]:
        """解析传奇装备接口的单个分类 JSON 为 DataRecord 列表。

        stash 接口返回 {lines: [...]}，每条记录含 detailsId / name / primaryValue 等。
        item_key 优先取 detailsId（防止同名不同底材覆盖），回退 itemId / name。
        """
        if not isinstance(payload, dict):
            return []

        lines = payload.get("lines", [])
        if not lines:
            print(
                f"Warning: category '{category}' returned empty lines, skipping",
                file=sys.stderr,
            )
            return []

        records: list[DataRecord] = []
        for line in lines:
            if not isinstance(line, dict):
                continue

            # item_key：优先 detailsId，回退 itemId，再回退 name
            item_key = (
                line.get("detailsId")
                or line.get("itemId")
                or line.get("name")
                or ""
            )
            if not item_key:
                continue
            item_key = str(item_key)

            item_name = str(line.get("name", item_key))

            value = line.get("primaryValue")
            if value is None or not isinstance(value, (int, float)) or value <= 0:
                continue

            sparkline = line.get("sparkLine") or line.get("sparkline") or {}

            records.append(
                DataRecord(
                    site="poe_ninja",
                    category=category,
                    item_key=item_key,
                    item_name=item_name,
                    value=float(value),
                    unit="Divine Orb",
                    extra={
                        "base_type": str(line.get("baseType", "")),
                        "listing_count": int(line.get("listingCount", 0) or 0),
                        "corrupted": bool(line.get("corrupted", False)),
                        "change_percent": float(sparkline.get("totalChange", 0.0) or 0.0),
                        "source_type": "stash",
                    },
                )
            )
        return records