#!/usr/bin/env python3
# slim_json.py - 大 JSON 瘦身器
"""零依赖 JSON 瘦身工具：将超大 JSON 压扁为高保真、合法的迷你样本。"""

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CLEAN_DIR = PROJECT_ROOT / "workspace" / "clean"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

MAX_DEPTH = 50


def _truncate_str(s, max_len):
    if len(s) <= max_len:
        return s
    return s[:max_len] + "…"


def _trim_value(value, max_str, depth=0, trim_log=None):
    if depth > MAX_DEPTH:
        return "<max-depth>"
    if isinstance(value, str):
        if len(value) > max_str:
            if trim_log is not None:
                preview = value[:40].replace("\n", "\\n").replace("\r", "\\r")
                trim_log.append(f"  字符串截断: \"{preview}...\" ({len(value)}→{max_str+1}字符)")
            return _truncate_str(value, max_str)
        return value
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        if all(not isinstance(v, (dict, list)) for v in value):
            return value
        return [_trim_value(v, max_str, depth + 1, trim_log) for v in value]
    if isinstance(value, dict):
        return {k: _trim_value(v, max_str, depth + 1, trim_log) for k, v in value.items()}
    return value


def _greedy_sample(obj_list, max_items, trim_log):
    if len(obj_list) <= max_items:
        return obj_list, set()
    all_keys_per_item = [set(item.keys()) if isinstance(item, dict) else set()
                         for item in obj_list]
    if not all_keys_per_item or not any(all_keys_per_item):
        return obj_list[:max_items], set()
    all_keys = set()
    for ks in all_keys_per_item:
        all_keys |= ks
    selected_indices = []
    covered_keys = set()
    null_or_empty_fields = {}
    for i, ks in enumerate(all_keys_per_item):
        null_count = sum(1 for k in ks
                         if obj_list[i].get(k) is None
                         or obj_list[i].get(k) == []
                         or obj_list[i].get(k) == {})
        null_or_empty_fields[i] = null_count
    remaining = list(range(len(obj_list)))
    for _ in range(max_items):
        if not remaining:
            break
        best_idx = None
        best_score = -1
        for idx in remaining:
            new_keys = all_keys_per_item[idx] - covered_keys
            null_fill = null_or_empty_fields.get(idx, 0)
            score = len(new_keys) * 2 + null_fill
            if score > best_score or (score == best_score and best_idx is not None and idx < best_idx):
                best_score = score
                best_idx = idx
        if best_idx is not None:
            selected_indices.append(best_idx)
            covered_keys |= all_keys_per_item[best_idx]
            remaining.remove(best_idx)
    cold_keys = all_keys - covered_keys
    return [obj_list[i] for i in selected_indices], cold_keys


def _trim_large_dict(d, max_dict_keys, trim_log):
    object_values = [v for v in d.values() if isinstance(v, dict)]
    if len(d) <= max_dict_keys or not object_values:
        return d, False
    trim_log.append(f"  大映射字典裁剪: {len(d)} 键 → 采样 {max_dict_keys} 个对象值")
    sorted_items = sorted(d.items(),
                          key=lambda kv: (len(kv[1]) if isinstance(kv[1], dict) else 0),
                          reverse=True)
    return dict(sorted_items[:max_dict_keys]), True


def slim(data, max_items, max_primitives, max_dict_keys, max_str):
    trim_log = []
    if data is None or isinstance(data, (str, int, float, bool)):
        return data, trim_log
    if isinstance(data, dict):
        for k in list(data.keys()):
            v = data[k]
            if isinstance(v, dict) and len(v) > max_dict_keys:
                v_obj = [vv for vv in v.values() if isinstance(vv, dict)]
                if v_obj:
                    data[k], trimmed = _trim_large_dict(v, max_dict_keys, trim_log)
                    if trimmed:
                        trim_log.append(f"    键 \"{k}\" 下的大映射被裁剪")
        result = {}
        for k, v in data.items():
            if isinstance(v, list) and v and all(isinstance(i, dict) for i in v):
                sampled, cold_keys = _greedy_sample(v, max_items, trim_log)
                result[k] = _trim_value(sampled, max_str, 0, trim_log)
                if cold_keys:
                    trim_log.append(f"    键 \"{k}\" 下有 {len(cold_keys)} 个冷门键未被覆盖: {sorted(cold_keys)}")
                    trim_log.append(f"    → 建议调大 --max-items 以覆盖更多字段")
            elif isinstance(v, list) and v and all(not isinstance(i, (dict, list)) for i in v):
                if len(v) > max_primitives:
                    trim_log.append(f"    键 \"{k}\" 纯标量数组: {len(v)} → {max_primitives}")
                    result[k] = _trim_value(v[:max_primitives], max_str, 0, trim_log)
                else:
                    result[k] = _trim_value(v, max_str, 0, trim_log)
            else:
                result[k] = _trim_value(v, max_str, 0, trim_log)
        return result, trim_log
    if isinstance(data, list):
        if data and all(isinstance(i, dict) for i in data):
            return slim({"_root": data}, max_items, max_primitives, max_dict_keys, max_str)
        if data and all(not isinstance(i, (dict, list)) for i in data):
            if len(data) > max_primitives:
                trim_log.append(f"  顶层标量数组: {len(data)} → {max_primitives}")
                trimmed = data[:max_primitives]
            else:
                trimmed = data
            return _trim_value(trimmed, max_str, 0, trim_log), trim_log
        return _trim_value(data, max_str, 0, trim_log), trim_log
    return data, trim_log


def main():
    parser = argparse.ArgumentParser(description="大 JSON 瘦身器")
    parser.add_argument("input_file", help="输入 JSON 文件路径")
    parser.add_argument("-o", "--output", default=None, help="输出路径")
    parser.add_argument("--max-items", type=int, default=2, help="对象数组采样上限（默认 2）")
    parser.add_argument("--max-primitives", type=int, default=3, help="纯标量数组保留前 N 项（默认 3）")
    parser.add_argument("--max-dict-keys", type=int, default=20, help="字典键数上限（默认 20）")
    parser.add_argument("--max-str", type=int, default=80, help="超长字符串截断阈值（默认 80）")
    args = parser.parse_args()
    input_path = Path(args.input_file)
    if not input_path.exists():
        print(f"[ERROR] 文件不存在: {input_path}", file=sys.stderr)
        sys.exit(1)
    try:
        raw_text = input_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        print(f"[ERROR] JSON 解析失败: {exc}", file=sys.stderr)
        sys.exit(1)
    original_size = len(raw_text.encode("utf-8"))
    slimmed, trim_log = slim(data, args.max_items, args.max_primitives, args.max_dict_keys, args.max_str)
    output_text = json.dumps(slimmed, ensure_ascii=False, indent=2)
    output_size = len(output_text.encode("utf-8"))
    output_lines = output_text.count("\n") + 1
    if args.output:
        out_path = Path(args.output)
    else:
        out_path = DEFAULT_CLEAN_DIR / (input_path.stem + ".json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(output_text, encoding="utf-8")
    reduction = (1 - output_size / original_size) * 100 if original_size > 0 else 0
    print(f"压缩前: {original_size:,} bytes")
    print(f"压缩后: {output_size:,} bytes")
    print(f"削减:   {reduction:.1f}%")
    print(f"输出行数: {output_lines}")
    print(f"保存至: {out_path}")
    if trim_log:
        print(f"\n裁剪明细 ({len(trim_log)} 项):")
        for line in trim_log:
            print(line)
    else:
        print("\n无需裁剪（数据已在阈值内）")


if __name__ == "__main__":
    main()