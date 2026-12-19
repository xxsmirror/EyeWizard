#!/usr/bin/env python3
"""poe2db 中文词典同步工具（全市场可交易物品）。

从 poe2db.tw/cn/ 多页面批量提取"英文官方名 -> 国服中文名"映射，
覆盖通货、传奇装备、预兆、精华、符文等全可交易分类。
支持本地 HTML 离线解析或联网批量抓取，输出为 UTF-8 JSON 文件。
"""

import argparse
import json
import sys
import time
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

# 项目根目录锚定（tools/ 的上一级）
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 内置全市场默认同步清单（核心通货与全传奇排在最前，同名键先到先得）
DEFAULT_SOURCES: list[tuple[str, str]] = [
    ("可堆叠通货", "https://poe2db.tw/cn/Stackable_Currency"),
    ("全传奇装备", "https://poe2db.tw/cn/Unique_item"),
    ("预兆", "https://poe2db.tw/cn/Omen"),
    ("精华", "https://poe2db.tw/cn/Essence"),
    ("增幅器/符文/灵魂核心", "https://poe2db.tw/cn/Augment"),
    ("液化情感", "https://poe2db.tw/cn/Liquid_Emotions"),
    ("催化剂", "https://poe2db.tw/cn/Catalysts"),
    ("裂片", "https://poe2db.tw/cn/Splinter"),
    ("地图碎片", "https://poe2db.tw/cn/Map_Fragments"),
    ("巅峰钥匙", "https://poe2db.tw/cn/Pinnacle_Keys"),
    ("宝库钥匙", "https://poe2db.tw/cn/Vault_Keys"),
    ("试炼硬币", "https://poe2db.tw/cn/Trial_Coins"),
    ("血脉辅助宝石", "https://poe2db.tw/cn/Lineage_Supports"),
    ("遗物", "https://poe2db.tw/cn/Relics"),
]


class _Poe2dbLinkParser(HTMLParser):
    """解析 poe2db 页面 HTML，提取英文名 -> 中文名映射。

    筛选规则：
    - 仅处理 <a> 标签，且必须带有 data-hover 属性
    - href 清洗：若以 /cn/ 开头先剥离该前缀；剩余部分必须是纯词条名
      （不含 http、/、?、# 且非空）
    - 文本提取优先级：若 <a> 内出现 <span class="uniqueName">，仅取该 span
      内文本（自动丢弃 uniqueTypeLine 底材名）；否则取 <a> 内全部文本
    - 跳过无有效文本的纯图标链接
    """

    def __init__(self) -> None:
        super().__init__()
        self._result: dict[str, str] = {}
        self._href: str | None = None
        self._all_text_parts: list[str] = []
        self._unique_text_parts: list[str] = []
        self._in_target: bool = False
        self._in_unique_name: bool = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = dict(attrs)
        if tag == "a":
            href = attrs_dict.get("href", "")
            has_hover = "data-hover" in attrs_dict
            if has_hover and href:
                # 剥离 /cn/ 前缀
                slug = href
                if slug.startswith("/cn/"):
                    slug = slug[len("/cn/"):]
                # 校验：纯词条名（不含 http、/、?、# 且非空）
                if slug and not any(c in slug for c in ("http", "/", "?", "#")):
                    self._in_target = True
                    self._href = slug
                    self._all_text_parts = []
                    self._unique_text_parts = []
                    self._in_unique_name = False
            return
        # 在目标 <a> 内追踪 uniqueName span
        if self._in_target and tag == "span":
            cls = attrs_dict.get("class", "")
            if "uniqueName" in cls.split():
                self._in_unique_name = True

    def handle_data(self, data: str) -> None:
        if self._in_target:
            self._all_text_parts.append(data)
            if self._in_unique_name:
                self._unique_text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "span" and self._in_unique_name:
            self._in_unique_name = False
            return
        if tag == "a" and self._in_target:
            # 优先使用 uniqueName 文本（若存在），否则回退到全部文本
            if self._unique_text_parts:
                text = "".join(self._unique_text_parts).strip()
            else:
                text = "".join(self._all_text_parts).strip()
            if text and self._href:
                # 英文键清洗：URL 解码 + 下划线转空格 + 去空白
                en_key = urllib.parse.unquote(self._href).replace("_", " ").strip()
                if en_key:
                    self._result[en_key] = text
            self._in_target = False
            self._href = None
            self._all_text_parts = []
            self._unique_text_parts = []
            self._in_unique_name = False


def parse_poe2db_html(html_text: str) -> dict[str, str]:
    """解析 poe2db 页面 HTML，返回 {英文名: 中文名} 映射（按英文键字母序排列）。

    Args:
        html_text: poe2db 页面的 HTML 文本（通货页或传奇装备页均可）。

    Returns:
        按英文键字母序排列的字典，键为清洗后的英文名，值为国服中文名。
    """
    parser = _Poe2dbLinkParser()
    parser.feed(html_text)
    return dict(sorted(parser._result.items()))


def parse_currency_html(html_text: str) -> dict[str, str]:
    """向后兼容别名：委托给通用解析器 parse_poe2db_html。"""
    return parse_poe2db_html(html_text)


def _merge_mapping(merged: dict[str, str], page_map: dict[str, str]) -> int:
    """将单页映射以 setdefault（先到先得）方式合并进总字典，返回本次新增条数。"""
    before = len(merged)
    for en_key, zh in page_map.items():
        merged.setdefault(en_key, zh)
    return len(merged) - before


def main() -> None:
    """CLI 入口：解析参数、获取 HTML（离线/联网）、解析映射、写出 JSON。"""
    parser = argparse.ArgumentParser(
        description="从 poe2db 批量提取 PoE2 国服可交易物品中英文映射字典"
    )
    parser.add_argument(
        "--from-file",
        type=Path,
        action="append",
        default=None,
        help="本地 HTML 文件路径（可重复传参，离线依次解析并合并）",
    )
    parser.add_argument(
        "--url",
        action="append",
        default=None,
        help="远程页面 URL（可重复传参；未传 --from-file 且未传 --url 时遍历默认清单）",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.0,
        help="批量联网抓取时两次请求之间的礼貌间隔秒数（>= 0，默认 1.0）",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "data" / "poe2_zh_map.json",
        help="输出 JSON 文件路径",
    )
    args = parser.parse_args()

    if args.delay < 0:
        print("错误: --delay 不能为负数", file=sys.stderr)
        sys.exit(1)

    # 构造任务清单：(显示名, 类型, 值)
    jobs: list[tuple[str, str, object]] = []
    if args.from_file:
        for fp in args.from_file:
            jobs.append((fp.name, "file", fp))
    if args.url:
        for u in args.url:
            jobs.append((u, "url", u))
    if not jobs:
        jobs = [(name, "url", url) for name, url in DEFAULT_SOURCES]

    total = len(jobs)
    merged: dict[str, str] = {}
    failed_pages: list[str] = []

    # 仅当存在联网任务时才创建共享 httpx.Client
    client = None
    for idx, (name, kind, value) in enumerate(jobs, 1):
        try:
            if kind == "file":
                html_text = value.read_text(encoding="utf-8")  # type: ignore[arg-type]
            else:
                import httpx

                if client is None:
                    headers = {
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/120.0.0.0 Safari/537.36"
                        )
                    }
                    client = httpx.Client(
                        timeout=30.0, headers=headers, follow_redirects=True
                    )
                response = client.get(value)  # type: ignore[arg-type]
                response.raise_for_status()
                html_text = response.text

            page_map = parse_poe2db_html(html_text)
            added = _merge_mapping(merged, page_map)
            print(f"[{idx}/{total}] {name}: 提取 {len(page_map)} 条，新增 {added} 条")
        except Exception as e:  # 单页容错：记录并继续，不中断整批
            print(f"警告: 处理失败 [{idx}/{total}] {name}: {e}", file=sys.stderr)
            failed_pages.append(name)
        # 联网任务之间按 --delay 休眠（最后一页后不休眠）
        if kind == "url" and idx < total:
            time.sleep(args.delay)

    if client is not None:
        try:
            client.close()
        except Exception:
            pass

    # 全部失败或最终提取总条数为 0：不覆盖已有输出文件
    if not merged:
        print("错误: 未提取到任何映射，不写入输出文件", file=sys.stderr)
        if failed_pages:
            print(f"失败页清单: {', '.join(failed_pages)}", file=sys.stderr)
        sys.exit(1)

    # 写出 JSON（按英文键排序，UTF-8）
    output_path = args.output
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(dict(sorted(merged.items())), f, ensure_ascii=False, indent=2, sort_keys=True)

    # 打印摘要
    print(f"同步完成: 共 {len(merged)} 条映射")
    print(f"输出文件: {output_path}")
    if failed_pages:
        print(f"失败页清单: {', '.join(failed_pages)}")


if __name__ == "__main__":
    main()

