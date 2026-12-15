# registry.py — 全局配置加载 + 插件自动发现注册器
"""负责：① 加载全局 settings.yaml；② 校验 config/sites.yaml；
       ③ 自动扫描 src/sites/ 发现插件；④ 汇聚配置与插件。"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# 基于 __file__ 锚定项目根目录（不受 cwd 影响）
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# ── 全局应用配置（dataclass 分组）────────────────────────


@dataclass(slots=True)
class StorageSettings:
    db_path: str = "data/eyewizard.db"
    busy_timeout_ms: int = 5000


@dataclass(slots=True)
class HttpSettings:
    default_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
    max_retries: int = 2
    backoff_base_seconds: float = 1.5
    cooldown_seconds: int = 1800
    proxy: str | None = None


@dataclass(slots=True)
class LoggingSettings:
    level: str = "INFO"
    log_file: str = "logs/eyewizard.log"
    max_bytes: int = 5_242_880
    backup_count: int = 3


@dataclass(slots=True)
class NotifierSettings:
    enabled: bool = True
    console: bool = True
    webhook_env_var: str = "EYEWIZARD_WEBHOOK_URL"


@dataclass(slots=True)
class SchedulerSettings:
    tick_seconds: int = 10


@dataclass(slots=True)
class AppSettings:
    storage: StorageSettings = field(default_factory=StorageSettings)
    http: HttpSettings = field(default_factory=HttpSettings)
    logging: LoggingSettings = field(default_factory=LoggingSettings)
    notifier: NotifierSettings = field(default_factory=NotifierSettings)
    scheduler: SchedulerSettings = field(default_factory=SchedulerSettings)


def _build_group(cls: type, raw: dict[str, Any] | None) -> Any:
    """从 YAML 字典构建分组 dataclass，过滤未知名但保留已知字段。"""
    if raw is None:
        return cls()
    valid_keys = cls.__dataclass_fields__.keys()
    filtered = {k: v for k, v in raw.items() if k in valid_keys}
    return cls(**filtered)


def load_settings(path: Path | None = None) -> AppSettings:
    """加载 config/settings.yaml，缺失则返回全默认值。"""
    if path is None:
        path = _PROJECT_ROOT / "config" / "settings.yaml"
    path = Path(path)
    if not path.exists():
        return AppSettings()
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return AppSettings(
        storage=_build_group(StorageSettings, raw.get("storage")),
        http=_build_group(HttpSettings, raw.get("http")),
        logging=_build_group(LoggingSettings, raw.get("logging")),
        notifier=_build_group(NotifierSettings, raw.get("notifier")),
        scheduler=_build_group(SchedulerSettings, raw.get("scheduler")),
    )

# ── 站点配置加载与严格校验 ──────────────────────────────

def load_site_configs(path: Path | None = None) -> dict[str, "SiteConfig"]:
    """读取 config/sites.yaml 的 sites 节点，严格校验字段名与类型。

    未知键名或非法类型均抛出 ValueError，严禁静默忽略。
    """
    from src.core.contracts import SiteConfig

    if path is None:
        path = _PROJECT_ROOT / "config" / "sites.yaml"
    path = Path(path)
    if not path.exists():
        return {}

    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)

    if data is None:
        return {}

    sites_node = data.get("sites")
    if sites_node is None:
        return {}

    if not isinstance(sites_node, dict):
        raise ValueError(
            f"config/sites.yaml 的 'sites' 节点必须是字典，"
            f"实际类型为 {type(sites_node).__name__}"
        )

    configs: dict[str, SiteConfig] = {}
    valid_fields = set(SiteConfig.__dataclass_fields__.keys())

    for site_key, site_raw in sites_node.items():
        if not isinstance(site_raw, dict):
            raise ValueError(
                f"站点 '{site_key}' 的配置必须是字典，"
                f"实际类型为 {type(site_raw).__name__}"
            )

        unknown_keys = set(site_raw.keys()) - valid_fields
        if unknown_keys:
            raise ValueError(
                f"站点 '{site_key}' 存在未知字段: "
                f"{sorted(unknown_keys)}；"
                f"合法字段为: {sorted(valid_fields)}"
            )

        config = SiteConfig(name=site_key, **site_raw)
        configs[site_key] = config

    return configs


# ── 插件自动发现 ─────────────────────────────────────────

def discover_plugins(sites_dir: Path | None = None) -> dict[str, type["SitePlugin"]]:
    """自动扫描 src/sites/ 目录，发现并注册具体插件类。

    规则：
    - 忽略以 "_" 开头的文件与目录
    - 支持单文件插件（xxx.py）与子包插件（xxx/__init__.py）
    - 仅收集继承自 SitePlugin 且非抽象的具体子类
    - 空占位文件安全跳过
    - 重复 site_name 立即抛出 ValueError
    """
    from src.core.contracts import SitePlugin

    if sites_dir is None:
        sites_dir = _PROJECT_ROOT / "src" / "sites"
    sites_dir = Path(sites_dir)

    if not sites_dir.is_dir():
        return {}

    plugins: dict[str, type] = {}

    def _try_register(cls: type) -> None:
        # 仅收集 SitePlugin 的具体子类（非 SitePlugin 本身）
        if not (isinstance(cls, type) and issubclass(cls, SitePlugin) and cls is not SitePlugin):
            return
        name = getattr(cls, "site_name", None)
        if name is None:
            return
        if name in plugins:
            raise ValueError(
                f"检测到重复的 site_name: '{name}'，"
                f"已注册自 {plugins[name].__module__}.{plugins[name].__qualname__}，"
                f"又来自 {cls.__module__}.{cls.__qualname__}"
            )
        plugins[name] = cls

    for entry in sorted(sites_dir.iterdir()):
        if entry.name.startswith("_"):
            continue
        if entry.is_file() and entry.suffix == ".py":
            _import_single_file(entry, entry.stem, _try_register)
        elif entry.is_dir() and (entry / "__init__.py").exists():
            _import_subpackage(entry, _try_register)

    return plugins  # type: ignore[return-value]


def _import_single_file(file_path: Path, module_name: str, register_fn) -> None:
    """动态导入单个 .py 文件并提取插件类。"""
    full_name = f"src.sites.{module_name}"
    spec = importlib.util.spec_from_file_location(full_name, file_path)
    if spec is None or spec.loader is None:
        return
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:
        return
    for attr_name in dir(module):
        obj = getattr(module, attr_name)
        if inspect.isclass(obj):
            register_fn(obj)


def _import_subpackage(pkg_dir: Path, register_fn) -> None:
    """动态导入子包（xxx/__init__.py）并提取插件类。"""
    pkg_name = pkg_dir.name
    full_pkg = f"src.sites.{pkg_name}"
    import src.sites  # noqa: F401
    spec = importlib.util.spec_from_file_location(
        full_pkg, pkg_dir / "__init__.py"
    )
    if spec is None or spec.loader is None:
        return
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:
        return
    for attr_name in dir(module):
        obj = getattr(module, attr_name)
        if inspect.isclass(obj):
            register_fn(obj)


# ── 汇聚：配置 ↔ 插件匹配 ───────────────────────────────

def resolve_enabled_sites(
    configs: dict[str, "SiteConfig"] | None = None,
    plugins: dict[str, type["SitePlugin"]] | None = None,
) -> list[tuple["SiteConfig", type["SitePlugin"]]]:
    """将已启用的 SiteConfig 与已发现的 Plugin 匹配。

    返回 (SiteConfig, PluginClass) 元组列表。
    对于已启用但找不到插件的配置，发出 warnings.warn 而非崩溃。
    """
    from src.core.contracts import SiteConfig

    if configs is None:
        configs = load_site_configs()
    if plugins is None:
        plugins = discover_plugins()

    result: list[tuple[SiteConfig, type]] = []
    for name, cfg in configs.items():
        if not cfg.enabled:
            continue
        plugin_cls = plugins.get(name)
        if plugin_cls is None:
            warnings.warn(
                f"站点 '{name}' 已启用但未找到对应插件，"
                f"请在 src/sites/{name}.py 中实现 SitePlugin。",
                stacklevel=2,
            )
            continue
        result.append((cfg, plugin_cls))

    return result