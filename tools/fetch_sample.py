#!/usr/bin/env python3
# fetch_sample.py - 一键拉取目标接口/网页原始数据
"""零依赖样本抓取工具：抓取 URL 原始响应并落盘到 workspace/raw/。"""

import argparse
import gzip
import os
import sys
import zlib
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen, ProxyHandler, build_opener
from urllib.error import HTTPError, URLError

# ── 路径锚定 ──
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RAW_DIR = PROJECT_ROOT / "workspace" / "raw"

# ── 编码容错 ──
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)


def _build_headers(extra_headers, cookie_file):
    headers = {
        "User-Agent": DEFAULT_UA,
        "Accept": "text/html,application/json,application/xhtml+xml,"
                  "application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
    }
    for h in extra_headers:
        if ":" in h:
            k, v = h.split(":", 1)
            headers[k.strip()] = v.strip()
        else:
            print(f"[WARN] 忽略格式错误的 header: {h}", file=sys.stderr)
    if cookie_file:
        try:
            cookie_text = Path(cookie_file).read_text(encoding="utf-8").strip()
            if cookie_text:
                headers["Cookie"] = cookie_text
        except Exception as exc:
            print(f"[ERROR] 读取 Cookie 文件失败: {exc}", file=sys.stderr)
            sys.exit(1)
    return headers


def _decompress(body, encoding):
    if encoding == "gzip":
        return gzip.decompress(body)
    if encoding == "deflate":
        try:
            return zlib.decompress(body)
        except zlib.error:
            return zlib.decompress(body, -zlib.MAX_WBITS)
    return body


def _detect_suffix(content_type, body, name):
    if name:
        for ext in (".json", ".html", ".htm", ".txt"):
            if name.lower().endswith(ext):
                return ext
        return ".txt"
    ct = content_type.lower()
    if "json" in ct:
        return ".json"
    if "html" in ct or "xml" in ct:
        return ".html"
    stripped = body.lstrip()[:256].lower()
    if stripped.startswith(b"{") or stripped.startswith(b"["):
        return ".json"
    if b"<html" in stripped or b"<!doctype" in stripped:
        return ".html"
    return ".txt"


def _detect_charset(content_type, body):
    for part in content_type.split(";"):
        part = part.strip()
        if part.lower().startswith("charset="):
            return part.split("=", 1)[1].strip().strip(chr(34)).strip(chr(39))
    return "utf-8"


def main():
    parser = argparse.ArgumentParser(description="零依赖样本抓取工具")
    parser.add_argument("url", help="目标 URL")
    parser.add_argument("-n", "--name", default=None, help="自定义文件名")
    parser.add_argument("-o", "--out-dir", default=None, help="输出目录")
    parser.add_argument("-H", "--header", action="append", default=[],
                        help="额外请求头 Key:Value，可重复")
    parser.add_argument("--cookie-file", default=None, help="Cookie 文件")
    parser.add_argument("--proxy", default=None, help="HTTP 代理")
    parser.add_argument("--timeout", type=int, default=15, help="超时秒数")
    args = parser.parse_args()

    out_dir = Path(args.out_dir) if args.out_dir else DEFAULT_RAW_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    headers = _build_headers(args.header, args.cookie_file)

    if args.proxy:
        opener = build_opener(ProxyHandler({"http": args.proxy, "https": args.proxy}))
        resp = opener.open(Request(args.url, headers=headers), timeout=args.timeout)
    else:
        resp = urlopen(Request(args.url, headers=headers), timeout=args.timeout)

    raw_body = resp.read()
    content_type = resp.headers.get("Content-Type", "")
    content_encoding = (resp.headers.get("Content-Encoding") or "").strip().lower()

    if content_encoding:
        try:
            raw_body = _decompress(raw_body, content_encoding)
        except Exception as exc:
            print(f"[WARN] 解压失败({content_encoding}): {exc}，使用原始数据",
                  file=sys.stderr)

    charset = _detect_charset(content_type, raw_body)
    try:
        text = raw_body.decode(charset, errors="replace")
    except (LookupError, UnicodeDecodeError):
        text = raw_body.decode("utf-8", errors="replace")

    suffix = _detect_suffix(content_type, raw_body, args.name)
    base_name = args.name
    if not base_name:
        parsed = urlparse(args.url)
        base_name = os.path.splitext(os.path.basename(parsed.path))[0] or "sample"
    if not base_name.lower().endswith(suffix):
        base_name += suffix

    out_path = out_dir / base_name
    out_path.write_text(text, encoding="utf-8")

    size_kb = len(raw_body) / 1024
    print(f"状态码: {resp.status}")
    print(f"体积: {size_kb:.1f} KB")
    print(f"保存至: {out_path}")
    if suffix == ".json":
        clean_path = PROJECT_ROOT / "workspace" / "clean" / base_name
        print(f"\n下一步瘦身命令:")
        print(f"  conda run -n EyeWizard python tools/slim_json.py \"{out_path}\" -o \"{clean_path}\"")


if __name__ == "__main__":
    main()