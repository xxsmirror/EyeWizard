# _template.py — 新增网站的黄金样板（文件名下划线开头，注册器不发现它）
"""复制本文件为 <站点名>.py，实现 fetch_raw / parse 即可接入底座。"""

from __future__ import annotations

from typing import Any

from src.core.contracts import DataRecord, HttpClientProtocol, SiteConfig, SitePlugin


class ExampleSitePlugin(SitePlugin):
    """极简参考实现：site_name / fetch_raw / parse / config.params 标准写法。"""

    # 站点标识：必须与 config/sites.yaml 中的站点键保持一致
    site_name: str = "example_site"

    def fetch_raw(self, client: HttpClientProtocol, config: SiteConfig) -> Any:
        """联网抓取：从 config.params 读取可变参数，返回原始数据。"""
        endpoint_url = config.params.get("endpoint_url")
        if not endpoint_url:
            raise ValueError("config.params 缺少 endpoint_url（接口地址）")
        # client 为底座注入的 HttpClientProtocol，插头无需关心其实现
        return client.get_json(endpoint_url, params=config.params.get("query", {}))

    def parse(self, raw_data: Any, config: SiteConfig) -> list[DataRecord]:
        """离线解析：纯函数，严禁任何网络或文件 IO。"""
        if not isinstance(raw_data, dict):
            return []
        records: list[DataRecord] = []
        for key, payload in raw_data.items():
            if not isinstance(payload, dict):
                continue
            value = payload.get("value")
            # 脏数据防御：缺失价格或类型不对的条目直接跳过
            if not isinstance(value, (int, float)):
                continue
            records.append(
                DataRecord(
                    site=self.site_name,                     # 固定站点名
                    category=str(key),                       # 分类（如 overview_type）
                    item_key=str(payload.get("id", key)),     # 稳定唯一标识
                    item_name=str(payload.get("name", key)),  # 可读展示名
                    value=float(value),                      # 核心基准价格
                    unit=str(payload.get("unit", "")),       # 计价基准单位
                    extra={                                  # 仅保留高价值精简辅助字段
                        "volume": payload.get("volume"),
                    },
                )
            )
        return records