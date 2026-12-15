# poe_ninja.py — 忍者网 poe2 经济数据插头
"""fetch_raw: 请求 poe.ninja poe2 API；parse: 映射为 DataRecord 列表。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from src.core.contracts import DataRecord, HttpClientProtocol, SiteConfig, SitePlugin


class PoeNinjaPlugin(SitePlugin):
    """poe.ninja poe2 经济数据插头。"""

    site_name: str = "poe_ninja"

    def fetch_raw(self, client: HttpClientProtocol, config: SiteConfig) -> Any:
        """请求 poe.ninja poe2 API，返回原始 JSON。"""
        base_url = config.params.get("base_url", "")
        league = config.params.get("league", "Standard")
        item_type = config.params.get("type", "Currency")
        url = f"{base_url}?league={league}&type={item_type}"
        return client.get_json(url)

    def parse(self, raw_data: Any, config: SiteConfig) -> list[DataRecord]:
        """将原始 JSON 解析为 DataRecord 列表。"""
        if not isinstance(raw_data, dict):
            return []

        core = raw_data.get("core", {})
        items = core.get("items", [])
        lines = raw_data.get("lines", [])
        primary_id = core.get("primary", "")

        # 构建 id → item 映射
        item_map: dict[str, dict] = {}
        for item in items:
            item_map[item["id"]] = item

        # 构建 id → line 映射
        line_map: dict[str, dict] = {}
        for line in lines:
            line_map[line["id"]] = line

        # 获取主货币名称作为 unit
        primary_item = item_map.get(primary_id, {})
        unit = primary_item.get("name", primary_id)

        records: list[DataRecord] = []
        for item in items:
            item_id = item["id"]
            line = line_map.get(item_id)
            if line is None:
                continue

            primary_value = line.get("primaryValue", 0.0)
            volume = line.get("volumePrimaryValue", 0.0)
            sparkline = line.get("sparkline", {})
            total_change = sparkline.get("totalChange", 0.0)

            record = DataRecord(
                site=config.name,
                category=item.get("category", "Unknown"),
                item_key=item_id,
                item_name=item.get("name", item_id),
                value=float(primary_value),
                unit=unit,
                collected_at=datetime.now(timezone.utc),
                extra={
                    "volume": volume,
                    "change_percent": total_change,
                    "max_volume_currency": line.get("maxVolumeCurrency", ""),
                    "max_volume_rate": line.get("maxVolumeRate", 0.0),
                    "details_id": item.get("detailsId", ""),
                },
            )
            records.append(record)

        return records