#!/usr/bin/env python3
"""poe2db 中文通货字典同步工具。

从 poe2db.tw/cn/Stackable_Currency 页面提取"英文官方名 -> 国服中文名"映射，
输出为 UTF-8 JSON 文件。支持本地 HTML 离线解析或联网抓取。
"""

import argparse
import json
import sys
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

# 项目根目录锚定（tools/ 的上一级）
PROJECT_ROOT = Path(__file__).resolve().parent.parent


class _CurrencyLinkParser(HTMLParser):
    """解析 poe2db 通货页面 HTML，提取英文名 -> 中文名映射。

    筛选规则：
    - 仅处理 <a> 标签
    - 必须带有 data-hover 属性
    - href 必须为相对词条名（不含 http、/、?、#）
    - 跳过无文字的纯图标链接
    """

    def __init__(self) -> None:
        super().__init__()
        self._result: dict[str, str] = {}
        self._href: str | None = None
        self._text_parts: list[str] = []
        self._in_target: bool = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        attrs_dict = dict(attrs)
        href = attrs_dict.get("href", "")
        has_hover = "data-hover" in attrs_dict
        # 筛选：带 data-hover 且 href 为相对词条名（不含 http、/、?、#）
        if has_hover and href and not any(c in href for c in ("http", "/", "?", "#")):
            self._in_target = True
            self._href = href
            self._text_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_target:
            self._text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_target:
            text = "".join(self._text_parts).strip()
            if text and self._href:
                # 英文键清洗：URL 解码 + 下划线转空格 + 去空白
                en_key = urllib.parse.unquote(self._href).replace("_", " ").strip()
                if en_key:
                    self._result[en_key] = text
            self._in_target = False
            self._href = None
            self._text_parts = []


def parse_currency_html(html_text: str) -> dict[str, str]:
    """解析 HTML 文本，返回 {英文名: 中文名} 映射（按英文键字母序排列）。

    Args:
        html_text: poe2db 通货页面的 HTML 文本。

    Returns:
        按英文键字母序排列的字典，键为清洗后的英文名，值为国服中文名。
    """
    parser = _CurrencyLinkParser()
    parser.feed(html_text)
    return dict(sorted(parser._result.items()))


def _fetch_html(url: str) -> str:
    """使用 httpx 抓取远程页面，返回 HTML 文本。"""
    import httpx

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    }
    try:
        with httpx.Client(timeout=30.0, headers=headers, follow_redirects=True) as client:
            response = client.get(url)
            response.raise_for_status()
            return response.text
    except httpx.HTTPError as e:
        print(f"错误: 抓取页面失败 - {e}", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    """CLI 入口：解析参数、获取 HTML、解析映射、写出 JSON。"""
    parser = argparse.ArgumentParser(
        description="从 poe2db 提取 PoE2 国服通货中英文映射字典"
    )
    parser.add_argument(
        "--from-file",
        type=Path,
        default=None,
        help="本地 HTML 文件路径（离线解析，不联网）",
    )
    parser.add_argument(
        "--url",
        type=str,
        default="https://poe2db.tw/cn/Stackable_Currency",
        help="远程页面 URL（默认: poe2db 通货页面）",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "data" / "poe2_zh_map.json",
        help="输出 JSON 文件路径",
    )
    args = parser.parse_args()

    # 获取 HTML
    if args.from_file is not None:
        try:
            html_text = args.from_file.read_text(encoding="utf-8")
        except Exception as e:
            print(f"错误: 读取文件失败 - {e}", file=sys.stderr)
            sys.exit(1)
    else:
        html_text = _fetch_html(args.url)

    # 解析映射
    mapping = parse_currency_html(html_text)

    if not mapping:
        print("警告: 未提取到任何通货映射", file=sys.stderr)
        sys.exit(1)

    # 写出 JSON
    output_path = args.output
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(mapping, f, ensure_ascii=False, indent=2, sort_keys=True)

    # 打印摘要
    print(f"提取完成: 共 {len(mapping)} 条通货映射")
    print(f"输出文件: {output_path}")
    print("前 5 条示例:")
    for i, (en, zh) in enumerate(list(mapping.items())[:5], 1):
        print(f"  {i}. {en} -> {zh}")


if __name__ == "__main__":
    main()
