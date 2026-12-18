# HANDOFF.md — 进度交接单
<!-- 硬规则：本文件采用只覆写、不追加原则，严禁写成流水账，始终控制在 50 行以内。 -->

---

## 当前阶段与验证基线

- **阶段**：Phase 0~4 底座 + poe_ninja 插头 + 分析模块 + 中文映射增强全部验收通过
- **环境**：Conda `EyeWizard` / Python 3.11
- **验证基线**：`conda run -n EyeWizard --no-capture-output python -m pytest`（172 passed）

---

## 最近已完成产出

| 产出 | 说明 | 状态 |
|------|------|------|
| Phase 0~3D | 底座全量（registry/validator/storage/http_client/notifier/scheduler/main） | ✅ |
| Phase 4 | poe_ninja 插头（fetch_raw/parse）+ 契约验收 + 离线单测 | ✅ |
| Slice 1 | `src/analysis/poe_ninja.py` 价格看板 + 涨跌幅 + Sparkline + CLI | ✅ |
| Slice 2 | `ew.cmd` 快捷启动器 + `tools/sync_poe2db_zh.py` 中文映射同步工具 | ✅ |
| Slice 3 | 分析模块中文映射 + 等宽对齐 + 自适应小数 + `--en`/`--zh-map` CLI | ✅ |

- 分析模块：只读 SQLite → 汇率看板（1 神圣石 = ? 崇高石 / ? 混沌石）→ 涨跌幅榜单 → Unicode Sparkline
- 中文映射：`data/poe2_zh_map.json` 主字典 + `config/poe2_zh_override.json` 人工补丁，默认显示国服中文，`--en` 切回英文
- 等宽对齐：`unicodedata.east_asian_width` 计算显示宽度，中英文混排列严格垂直对齐
- `--item` 支持中文译名 / 英文 item_name / item_key 模糊搜索，不影响汇率看板与 Exalted 折算
- CLI：`python -m src.analysis.poe_ninja`（--window / --tolerance / --min-value / --top / --points / --item / --en / --zh-map）

---

## 当前卡点 / 待决事项

- **无阻塞卡点**：poe.ninja 接口直连 200 OK，真实采集闭环可用。

---

## 下个窗口的第一步

> 1. 扩展新站点插头：复制 `src/sites/_template.py` → 实现 fetch_raw/parse → `config/sites.yaml` 注册 → 离线单测。
> 2. 新插件自动被 `tests/test_contracts.py` 契约验收覆盖，无需改底座。
> 3. 真实采集闭环：`conda run -n EyeWizard python -m src.main --once --site poe_ninja`。
> 4. 异动告警模块可复用 `analyze()` 纯函数接口（传入 Connection 即出结果）。

