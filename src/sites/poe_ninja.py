# poe_ninja.py — 忍者网 poe2 经济数据插头
"""fetch_raw: 请求 poe.ninja poe2 接口；parse: 离线映射为 DataRecord 列表。"""

from __future__ import annotations

from typing import Any

from src.core.contracts import DataRecord, HttpClientProtocol, SiteConfig, SitePlugin


class PoeNinjaPlugin(SitePlugin):
    """poe.ninja poe2 经济数据插头。"""

    site_name: str = "poe_ninja"

    def fetch_raw(self, client: HttpClientProtocol, config: SiteConfig) -> Any:
        """联网抓取：按 overview_types 逐个请求，返回 {overview_type: 原始JSON}。"""
        endpoint_url = config.params.get("endpoint_url")
        league = config.params.get("league")
        overview_types = config.params.get("overview_types")
        if not endpoint_url:
            raise ValueError("config.params 缺少 endpoint_url（接口地址）")
        if not league:
            raise ValueError("config.params 缺少 league（赛季名）")
        if not overview_types:
            raise ValueError("config.params 缺少 overview_types（分类列表）")

        raw: dict[str, Any] = {}
        for overview_type in overview_types:
            # league 与 type 交给 HttpClientProtocol 统一做 URL 编码
            raw[overview_type] = client.get_json(
                endpoint_url, params={"league": league, "type": overview_type}
            )
        return raw

    def parse(self, raw_data: Any, config: SiteConfig) -> list[DataRecord]:
        """离线解析：{overview_type: 原始JSON} → DataRecord 列表（纯函数，无任何 IO）。"""
        records: list[DataRecord] = []
        for overview_type, payload in self._unwrap(raw_data, config):
            records.extend(self._parse_overview(overview_type, payload))
        return records

    @staticmethod
    def _unwrap(raw_data: Any, config: SiteConfig) -> list[tuple[str, dict]]:
        """归一化输入：兼容 fetch_raw 的包装结构与直接的原始 JSON。"""
        if not isinstance(raw_data, dict):
            return []
        # 直接原始 JSON（产物上含 lines/core/items 键）
        if "lines" in raw_data or "core" in raw_data:
            overview_types = config.params.get("overview_types") or ["Currency"]
            return [(overview_types[0], raw_data)]
        # fetch_raw 返回的包装结构 {overview_type: 原始JSON}
        return [(str(k), v) for k, v in raw_data.items() if isinstance(v, dict)]

    @staticmethod
    def _parse_overview(overview_type: str, payload: Any) -> list[DataRecord]:
        """解析单个分类的原始 JSON 为 DataRecord 列表。"""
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