# contracts.py - 插件基类 + 统一输出数据结构
"""核心契约：定义插头与底座之间的唯一桥梁。"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, ClassVar, Protocol


@dataclass(slots=True, frozen=True)
class DataRecord:
    """统一数据记录，所有站点产出必须符合此结构。"""
    site: str
    category: str
    item_key: str
    item_name: str
    value: float
    unit: str
    collected_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class SiteConfig:
    """站点运行配置，由 sites.yaml 加载。"""
    name: str
    enabled: bool = True
    interval_seconds: int = 900
    min_delay_seconds: float = 2.0
    jitter_seconds: float = 1.0
    timeout_seconds: float = 15.0
    min_expected_records: int = 1
    cookie_file: str | None = None
    params: dict[str, Any] = field(default_factory=dict)


class HttpClientProtocol(Protocol):
    """HTTP 客户端协议插头调用，无需了解底座实现。"""

    def get_json(self, url: str, *, params: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None) -> Any: ...

    def get_text(self, url: str, *, params: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None) -> str: ...


class SitePlugin(ABC):
    """站点插头基类：fetch_raw 与 parse 分离。"""

    site_name: ClassVar[str]

    @abstractmethod
    def fetch_raw(self, client: HttpClientProtocol, config: SiteConfig) -> Any:
        """联网抓取原始数据。"""

    @abstractmethod
    def parse(self, raw_data: Any, config: SiteConfig) -> list[DataRecord]:
        """离线解析原始数据为 DataRecord 列表。"""