"""PoE Ninja 本地数据只读查询与涨跌幅分析工具。

基于本地 SQLite 数据库中的 poe_ninja 采集数据，提供：
- 神圣石锚定汇率看板（1 Divine = ? Exalted / ? Chaos）
- 通货涨跌幅榜单（按回溯时间窗口计算，底价过滤）
- 迷你走势线（Unicode Sparkline）
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

# ─── 常量 ───

SPARK_CHARS = "▁▂▃▄▅▆▇█"
SPARK_CHARS_ASCII = "_.-=*#@%"

SITE_DEFAULT = "poe_ninja"
CATEGORY_DEFAULT = "Currency"


# ─── 中文映射与显示宽度工具 ───

def load_zh_map(
    zh_map_path: Path | None,
    override_path: Path | None,
) -> dict[str, str]:
    """加载中英文映射字典，支持人工补丁覆盖。

    文件不存在、为空或格式异常时优雅降级，绝不报错崩溃。
    人工补丁中的同名键覆盖主字典。
    """
    result: dict[str, str] = {}

    # 主字典
    if zh_map_path is not None and zh_map_path.exists():
        try:
            data = json.loads(zh_map_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                result.update(data)
        except (json.JSONDecodeError, OSError):
            pass

    # 人工补丁（优先级更高）
    if override_path is not None and override_path.exists():
        try:
            data = json.loads(override_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                result.update(data)
        except (json.JSONDecodeError, OSError):
            pass

    return result


def translate_name(
    item_name: str,
    zh_map: dict[str, str],
    en_mode: bool = False,
) -> str:
    """将英文 item_name 翻译为国服中文名。

    匹配规则（优先级递减）：
    1. 精确匹配
    2. 大小写不敏感匹配
    3. 规范化匹配：统一转小写并移除非字母数字字符（如撇号），
       解决 poe2db 链接省略撇号（Architects Orb）与忍者网 item_name
       带撇号（Architect's Orb）不一致的问题。
    仍未命中时原样保留英文。
    en_mode 为 True 时强制返回英文原名。
    """
    if en_mode or not zh_map:
        return item_name
    # 第一级：精确匹配
    if item_name in zh_map:
        return zh_map[item_name]
    # 第二级：大小写不敏感匹配
    lower_map = {k.lower(): v for k, v in zh_map.items()}
    if item_name.lower() in lower_map:
        return lower_map[item_name.lower()]
    # 第三级：规范化匹配（去撇号等非字母数字字符）
    norm_key = re.sub(r"[^a-z0-9]", "", item_name.lower())
    norm_map = {re.sub(r"[^a-z0-9]", "", k.lower()): v for k, v in zh_map.items()}
    if norm_key in norm_map:
        return norm_map[norm_key]
    return item_name


def display_width(text: str) -> int:
    """计算字符串在终端中的显示宽度。

    东亚宽字符（W/F）占 2 格，其余占 1 格。
    """
    width = 0
    for ch in text:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            width += 2
        else:
            width += 1
    return width


def pad_right(text: str, target_width: int) -> str:
    """左对齐补齐：右侧补空格至目标显示宽度。"""
    current = display_width(text)
    return text + " " * max(0, target_width - current)


def pad_left(text: str, target_width: int) -> str:
    """右对齐补齐：左侧补空格至目标显示宽度。"""
    current = display_width(text)
    return " " * max(0, target_width - current) + text


# ─── 数据模型 ───

@dataclass
class PriceRecord:
    """单条价格记录。"""
    item_key: str
    item_name: str
    value: float
    unit: str
    collected_at: str  # ISO 8601 UTC: YYYY-MM-DDTHH:MM:SSZ


@dataclass
class ExchangeRate:
    """倒算汇率条目。"""
    label: str               # 如 "1 Divine = 260.8 Exalted"
    rate: float              # 汇率数值
    change_pct: Optional[float]  # 涨跌幅，None 表示 N/A


@dataclass
class ChangeItem:
    """涨跌幅榜单条目。"""
    item_key: str
    item_name: str
    current_value: float
    baseline_value: Optional[float]
    change_pct: Optional[float]
    exalted_equivalent: Optional[float]  # 折合崇高石
    sparkline: str

@dataclass
class AnalysisResult:
    """完整分析结果。"""
    latest_ts: Optional[str]
    exchange_rates: list[ExchangeRate]
    change_items: list[ChangeItem]





# ─── 数据库操作 ───

def _project_root() -> Path:
    """基于 __file__ 锚定项目根目录。"""
    return Path(__file__).resolve().parent.parent.parent


def default_db_path() -> Path:
    """返回默认数据库路径。"""
    return _project_root() / "data" / "eyewizard.db"


def open_readonly_db(db_path: Path) -> sqlite3.Connection:
    """以只读模式打开 SQLite 数据库，绝不影响后台写入进程。"""
    if not db_path.exists():
        raise FileNotFoundError(f"数据库文件不存在: {db_path}")
    # 构造 URI：Windows 路径需加前导 /
    posix_path = db_path.as_posix()
    if not posix_path.startswith("/"):
        posix_path = "/" + posix_path
    uri = f"file:{posix_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    return conn


def fetch_latest_ts(
    conn: sqlite3.Connection,
    site: str = SITE_DEFAULT,
    category: str = CATEGORY_DEFAULT,
) -> Optional[str]:
    """获取指定站点/分类的最新采集时间戳。"""
    row = conn.execute(
        "SELECT MAX(collected_at) FROM records WHERE site = ? AND category = ?",
        (site, category),
    ).fetchone()
    return row[0] if row and row[0] else None


def fetch_item_records(
    conn: sqlite3.Connection,
    site: str,
    category: str,
    item_key: str,
    limit: int = 0,
) -> list[PriceRecord]:
    """获取指定 item_key 的价格记录（按时间降序）。"""
    sql = (
        "SELECT item_key, item_name, value, unit, collected_at "
        "FROM records "
        "WHERE site = ? AND category = ? AND item_key = ? "
        "ORDER BY collected_at DESC"
    )
    rows = conn.execute(sql, (site, category, item_key)).fetchall()
    records = [
        PriceRecord(
            item_key=r[0], item_name=r[1], value=r[2],
            unit=r[3], collected_at=r[4],
        )
        for r in rows
    ]
    if limit > 0:
        records = records[:limit]
    return records


def fetch_all_item_keys(
    conn: sqlite3.Connection,
    site: str,
    category: str,
) -> list[str]:
    """获取所有不重复的 item_key（按字母序）。"""
    rows = conn.execute(
        "SELECT DISTINCT item_key FROM records "
        "WHERE site = ? AND category = ? ORDER BY item_key",
        (site, category),
    ).fetchall()
    return [r[0] for r in rows]


def find_baseline_record(
    conn: sqlite3.Connection,
    site: str,
    category: str,
    item_key: str,
    target_ts: str,
    tolerance_minutes: int,
) -> Optional[PriceRecord]:
    """在 target_ts ± tolerance_minutes 范围内找距离最近的历史记录。

    若无匹配记录则返回 None，严禁拿时间跨度不符的记录硬算。
    """
    target_dt = _parse_ts(target_ts)
    if target_dt is None:
        return None
    lower = (target_dt - timedelta(minutes=tolerance_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    upper = (target_dt + timedelta(minutes=tolerance_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

    rows = conn.execute(
        "SELECT item_key, item_name, value, unit, collected_at "
        "FROM records "
        "WHERE site = ? AND category = ? AND item_key = ? "
        "AND collected_at >= ? AND collected_at <= ?",
        (site, category, item_key, lower, upper),
    ).fetchall()

    if not rows:
        return None

    # 在容差窗口内找距离 target 最近的一条
    best = None
    best_diff = float("inf")
    for r in rows:
        rec_dt = _parse_ts(r[4])
        if rec_dt is None:
            continue
        diff = abs((rec_dt - target_dt).total_seconds())
        if diff < best_diff:
            best_diff = diff
            best = r

    if best is None:
        return None
    return PriceRecord(
        item_key=best[0], item_name=best[1], value=best[2],
        unit=best[3], collected_at=best[4],
    )


# ─── 指标计算（纯函数，可独立单测） ───

def _parse_ts(ts: str) -> Optional[datetime]:
    """解析 ISO 8601 UTC 时间戳，失败返回 None。"""
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _parse_window(window_str: str) -> timedelta:
    """解析回溯窗口字符串，如 '30m', '6h', '24h'。"""
    s = window_str.strip().lower()
    if s.endswith("m"):
        return timedelta(minutes=int(s[:-1]))
    elif s.endswith("h"):
        return timedelta(hours=int(s[:-1]))
    else:
        raise ValueError(f"无法解析窗口格式: {window_str}（请使用如 30m 或 6h）")


def compute_change_pct(current: float, baseline: Optional[float]) -> Optional[float]:
    """计算涨跌幅百分比；基准价为 None 或 0 时返回 None。"""
    if baseline is None or baseline == 0:
        return None
    return (current - baseline) / abs(baseline) * 100.0


def generate_sparkline(values: list[float]) -> str:
    """根据价格序列生成迷你走势线（8 级 Unicode 块字符）。

    边界处理：单点或所有值相同时输出居中字符 ▄，严禁除零。
    """
    if not values:
        return ""
    if len(values) == 1:
        return "▄"
    vmin = min(values)
    vmax = max(values)
    if vmax == vmin:
        # 横盘：全部用居中字符
        return "▄" * len(values)
    chars = []
    for v in values:
        idx = int((v - vmin) / (vmax - vmin) * 7)
        idx = max(0, min(7, idx))
        chars.append(SPARK_CHARS[idx])
    return "".join(chars)


def build_exchange_rates(
    latest_records: dict[str, PriceRecord],
    baseline_records: dict[str, Optional[PriceRecord]],
    zh_map: dict[str, str] | None = None,
    en_mode: bool = False,
) -> list[ExchangeRate]:
    """构建汇率看板：1 Divine = ? Exalted / ? Chaos。

    同时基于回溯窗口计算该倒算汇率的涨跌幅。
    若缺失对应通货或值为 0，安全降级不报错。
    zh_map 非空时通货名翻译为国服中文（en_mode=True 强制英文）。
    """
    zh_map = zh_map or {}

    # 神圣石显示名（锚定基准）
    divine_name = translate_name("Divine Orb", zh_map, en_mode)

    rates: list[ExchangeRate] = []

    for src_key, fallback_en in [("exalted", "Exalted"), ("chaos", "Chaos")]:
        latest = latest_records.get(src_key)
        if latest is None or latest.value == 0:
            display = translate_name(fallback_en, zh_map, en_mode)
            rates.append(ExchangeRate(
                label=f"1 {divine_name} = N/A {display}",
                rate=0.0,
                change_pct=None,
            ))
            continue

        rate = 1.0 / latest.value
        baseline = baseline_records.get(src_key)
        if baseline is not None and baseline.value != 0:
            baseline_rate = 1.0 / baseline.value
            change = compute_change_pct(rate, baseline_rate)
        else:
            change = None

        display = translate_name(latest.item_name, zh_map, en_mode)
        rates.append(ExchangeRate(
            label=f"1 {divine_name} = {rate:.1f} {display}",
            rate=rate,
            change_pct=change,
        ))

    return rates


# ─── 分析编排 ───

def analyze(
    conn: sqlite3.Connection,
    site: str = SITE_DEFAULT,
    category: str = CATEGORY_DEFAULT,
    window_str: str = "24h",
    tolerance: int = 30,
    min_value: float = 0.01,
    item_filter: Optional[str] = None,
    top: int = 15,
    points: int = 8,
    zh_map: dict[str, str] | None = None,
    en_mode: bool = False,
) -> AnalysisResult:
    """核心分析函数：查询数据库并返回汇率看板与涨跌幅榜单。

    参数:
        conn: SQLite 连接（只读）
        site: 站点标识，默认 'poe_ninja'
        category: 分类，默认 'Currency'
        window_str: 回溯窗口，如 '24h'
        tolerance: 回溯时间匹配容差（分钟）
        min_value: 底价过滤阈值（Divine 单位），0 表示不过滤
        item_filter: 按 item_key / item_name / 中文译名模糊筛选（不区分大小写）
        top: 榜单显示条数，0 表示不限制
        points: 迷你走势线取最近几次快照
        zh_map: 中英文映射字典，非空时通货名翻译为国服中文
        en_mode: 强制显示英文原名（True 时忽略 zh_map 翻译）
    """
    zh_map = zh_map or {}

    latest_ts = fetch_latest_ts(conn, site, category)
    if latest_ts is None:
        return AnalysisResult(latest_ts=None, exchange_rates=[], change_items=[])

    window = _parse_window(window_str)
    latest_dt = _parse_ts(latest_ts)
    if latest_dt is None:
        return AnalysisResult(latest_ts=latest_ts, exchange_rates=[], change_items=[])

    target_dt = latest_dt - window
    target_str = target_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    item_keys = fetch_all_item_keys(conn, site, category)

    # 预取所有 item 的数据
    item_data: dict[str, dict] = {}
    for key in item_keys:
        recent = fetch_item_records(conn, site, category, key, limit=points)
        baseline = find_baseline_record(conn, site, category, key, target_str, tolerance)
        item_data[key] = {
            "latest": recent[0] if recent else None,
            "recent": recent,
            "baseline": baseline,
        }

    # 构建汇率看板（基于全量数据，不受 --item 筛选影响）
    latest_records = {k: v["latest"] for k, v in item_data.items() if v["latest"]}
    baseline_records = {k: v["baseline"] for k, v in item_data.items()}
    exchange_rates = build_exchange_rates(latest_records, baseline_records, zh_map, en_mode)

    # 折合崇高石基准（基于全量数据）
    exalted_latest = latest_records.get("exalted")

    # 构建涨跌幅榜单（基于全量数据）
    change_items: list[ChangeItem] = []

    for key, data in item_data.items():
        if key == "divine":
            continue  # divine 由汇率看板体现

        latest = data["latest"]
        if latest is None:
            continue

        baseline = data["baseline"]

        # 底价过滤：保留 max(当前价, 基准价) >= min_value 的条目
        if min_value > 0:
            if baseline is not None:
                if max(latest.value, baseline.value) < min_value:
                    continue
            else:
                if latest.value < min_value:
                    continue

        change_pct = compute_change_pct(
            latest.value, baseline.value if baseline else None
        )

        # 折合崇高石
        exalted_equiv: Optional[float] = None
        if exalted_latest and exalted_latest.value > 0:
            exalted_equiv = latest.value / exalted_latest.value

        # Sparkline（取最近 points 次，按时间升序）
        sparkline_values = [r.value for r in reversed(data["recent"])]
        sparkline = generate_sparkline(sparkline_values)

        # 翻译通货名称为中文
        display_name = translate_name(latest.item_name, zh_map, en_mode)

        change_items.append(ChangeItem(
            item_key=key,
            item_name=display_name,
            current_value=latest.value,
            baseline_value=baseline.value if baseline else None,
            change_pct=change_pct,
            exalted_equivalent=exalted_equiv,
            sparkline=sparkline,
        ))

    # 应用 item 筛选（仅作用于榜单条目，不影响汇率看板与 Exalted 折算）
    if item_filter:
        fl = item_filter.lower()
        change_items = [
            item for item in change_items
            if (fl in item.item_key.lower()
                    or fl in item.item_name.lower())
        ]

    # 排序：有有效涨跌幅的条目排在前面，按 abs(涨跌幅) 降序；
    #         涨跌幅为 N/A 的条目排在后面，按当前价降序
    change_items.sort(key=lambda x: (
        x.change_pct is None,                              # False(有效)在前
        -(abs(x.change_pct) if x.change_pct is not None else 0),  # abs 降序
        -x.current_value,                                   # 当前价降序
    ))

    # 限制条数（指定了 --item 时忽略 --top 限制）
    if top > 0 and not item_filter:
        change_items = change_items[:top]

    return AnalysisResult(
        latest_ts=latest_ts,
        exchange_rates=exchange_rates,
        change_items=change_items,
    )


# ─── 终端渲染 ───

def _ensure_utf8_stdout() -> bool:
    """尝试将 stdout 设为 UTF-8，返回是否成功。"""
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
            return True
    except (AttributeError, OSError, ValueError):
        pass
    return False


def _sparkline_str(sparkline: str, utf8_ok: bool) -> str:
    """根据 UTF-8 可用性返回 Sparkline 字符串，失败降级为 ASCII。"""
    if utf8_ok:
        return sparkline
    return sparkline.translate(str.maketrans(SPARK_CHARS, SPARK_CHARS_ASCII))


def _format_change(change_pct: Optional[float]) -> str:
    """格式化涨跌幅：+4.3% / -3.2% / N/A。"""
    if change_pct is None:
        return "N/A"
    sign = "+" if change_pct >= 0 else ""
    return f"{sign}{change_pct:.1f}%"


def _format_price(value: float) -> str:
    """格式化价格，自适应小数位。

    value >= 10: 保留 2 位小数（如 1221.00）
    0.1 <= value < 10: 保留 4 位小数（如 2.1700）
    value < 0.1: 保留 6 位小数（如 0.003835）
    """
    if value >= 10:
        return f"{value:.2f}"
    elif value >= 0.1:
        return f"{value:.4f}"
    else:
        return f"{value:.6f}"


def _format_exalted(eq: Optional[float]) -> str:
    """格式化折合崇高石。"""
    if eq is None:
        return "N/A"
    return f"{eq:.1f}"


def render(
    result: AnalysisResult,
    utf8_ok: bool = True,
    window_str: str = "24h",
    min_value: float = 0.01,
    en_mode: bool = False,
) -> str:
    """渲染终端输出文本。

    en_mode 为 True 时汇率看板标题使用英文通货名。
    Item 列与数值列使用东亚等宽对齐，防止中英文混排歪楼。
    """
    lines: list[str] = []

    # 标题栏
    lines.append("=" * 80)
    if result.latest_ts:
        lines.append(
            f"  PoE Ninja 价格看板  |  快照: {result.latest_ts}  |  窗口: {window_str}"
        )
    else:
        lines.append("  PoE Ninja 价格看板")
    lines.append("=" * 80)
    lines.append("")

    # 汇率看板
    divine_label = "Divine" if en_mode else "神圣石"
    lines.append(f"【汇率看板】 1 {divine_label} 锚定")

    # 对齐汇率看板的数值与涨跌幅
    if result.exchange_rates:
        max_label_w = max(display_width(r.label) for r in result.exchange_rates)
        for rate in result.exchange_rates:
            change_str = _format_change(rate.change_pct)
            lines.append(
                f"  {pad_right(rate.label, max_label_w)}  "
                f"{pad_left(change_str, 10)}"
            )
    lines.append("")

    # 涨跌幅榜单
    filter_note = f"  底价过滤: ≥{min_value} Div" if min_value > 0 else ""
    lines.append(f"【涨跌幅榜单】{filter_note}")
    if not result.change_items:
        lines.append("  暂无符合条件的通货。")
    else:
        # 动态计算 Item 列宽（最小 24，不小于最长名 + 2）
        item_col_w = 24
        for item in result.change_items:
            w = display_width(item.item_name)
            if w + 2 > item_col_w:
                item_col_w = w + 2

        price_col_w = 12
        change_col_w = 8
        exalted_col_w = 8

        # 表头
        lines.append(
            f"  {'#':>3}  "
            f"{pad_right('Item', item_col_w)}  "
            f"{pad_left('Price(Div)', price_col_w)}  "
            f"{pad_left('Change', change_col_w)}  "
            f"{pad_left('Exalted', exalted_col_w)}  "
            f"{'Trend':<8}"
        )
        # 分隔线
        lines.append(
            f"  {'--':>3}  "
            f"{pad_right('-' * item_col_w, item_col_w)}  "
            f"{pad_left('-' * price_col_w, price_col_w)}  "
            f"{pad_left('-' * change_col_w, change_col_w)}  "
            f"{pad_left('-' * exalted_col_w, exalted_col_w)}  "
            f"{'-' * 8}"
        )
        # 数据行
        for i, item in enumerate(result.change_items, 1):
            spark = _sparkline_str(item.sparkline, utf8_ok)
            lines.append(
                f"  {i:>3}  "
                f"{pad_right(item.item_name, item_col_w)}  "
                f"{pad_left(_format_price(item.current_value), price_col_w)}  "
                f"{pad_left(_format_change(item.change_pct), change_col_w)}  "
                f"{pad_left(_format_exalted(item.exalted_equivalent), exalted_col_w)}  "
                f"{spark}"
            )
    lines.append("")

    return "\n".join(lines)


# ─── CLI 入口 ───

def main():
    """命令行入口：python -m src.analysis.poe_ninja"""
    parser = argparse.ArgumentParser(
        description="PoE Ninja 本地价格查询与涨跌幅分析工具",
    )
    parser.add_argument(
        "--db", type=Path, default=None,
        help="SQLite 数据库路径（默认 data/eyewizard.db）",
    )
    parser.add_argument(
        "--window", default="24h",
        help="回溯窗口，如 30m、6h、24h（默认 24h）",
    )
    parser.add_argument(
        "--tolerance", type=int, default=30,
        help="回溯时间匹配容差（分钟，默认 30）",
    )
    parser.add_argument(
        "--min-value", type=float, default=0.01,
        help="底价过滤阈值（Divine 单位，默认 0.01；传 0 表示不过滤）",
    )
    parser.add_argument(
        "--top", type=int, default=15,
        help="榜单显示条数（默认 15）",
    )
    parser.add_argument(
        "--points", type=int, default=8,
        help="迷你走势线取最近几次快照（默认 8）",
    )
    parser.add_argument(
        "--item", default=None,
        help="按 item_key / item_name / 中文译名模糊筛选（不区分大小写）",
    )
    parser.add_argument(
        "--en", action="store_true",
        help="强制显示英文通货名（默认显示国服中文名）",
    )
    parser.add_argument(
        "--zh-map", type=Path, default=None,
        help="中英文映射字典路径（默认 data/poe2_zh_map.json）",
    )
    args = parser.parse_args()

    db_path = args.db if args.db else default_db_path()

    if not db_path.exists():
        print(f"错误：数据库文件不存在: {db_path}")
        sys.exit(0)

    # 加载中英文映射字典
    zh_map_path = args.zh_map if args.zh_map else _project_root() / "data" / "poe2_zh_map.json"
    override_path = _project_root() / "config" / "poe2_zh_override.json"
    zh_map = load_zh_map(zh_map_path, override_path)

    try:
        conn = open_readonly_db(db_path)
    except (FileNotFoundError, sqlite3.Error) as e:
        print(f"错误：无法打开数据库: {e}")
        sys.exit(1)

    try:
        result = analyze(
            conn,
            window_str=args.window,
            tolerance=args.tolerance,
            min_value=args.min_value,
            item_filter=args.item,
            top=args.top,
            points=args.points,
            zh_map=zh_map,
            en_mode=args.en,
        )
    except ValueError as e:
        print(f"错误：{e}")
        sys.exit(1)
    except sqlite3.OperationalError as e:
        print(f"错误：数据库表结构不正确: {e}")
        sys.exit(1)
    finally:
        conn.close()

    if result.latest_ts is None:
        print("数据库中暂无 poe_ninja Currency 数据。")
        sys.exit(0)

    utf8_ok = _ensure_utf8_stdout()
    output = render(
        result,
        utf8_ok=utf8_ok,
        window_str=args.window,
        min_value=args.min_value,
        en_mode=args.en,
    )
    print(output)


if __name__ == "__main__":
    main()

