# HANDOFF.md — 进度交接单
<!-- 硬规则：本文件采用只覆写、不追加原则，严禁写成流水账，始终控制在 50 行以内。 -->

---

## 当前阶段与验证基线

- **阶段**：Phase 0~4 底座 + poe_ninja 插头 + 分析模块全部验收通过
- **环境**：Conda `EyeWizard` / Python 3.11
- **验证基线**：`conda run -n EyeWizard --no-capture-output python -m pytest -v`（133 passed）

---

## 最近已完成产出

| 产出 | 说明 | 状态 |
|------|------|------|
| Phase 0~3D | 底座全量（registry/validator/storage/http_client/notifier/scheduler/main） | ✅ 95 tests |
| Phase 4 | poe_ninja 插头（fetch_raw/parse）+ 契约验收 + 离线单测 | ✅ |
| Slice 1 | `src/analysis/poe_ninja.py` 价格看板 + 涨跌幅 + Sparkline + CLI | ✅ 38 tests |

- 分析模块：只读 SQLite 查询 → 汇率看板（1 Div = ? Ex / ? Chaos）→ 涨跌幅榜单（回溯窗口 + 底价过滤）→ Unicode Sparkline
- CLI：`python -m src.analysis.poe_ninja`（--window / --tolerance / --min-value / --top / --points / --item）

---

## 当前卡点 / 待决事项

- **无阻塞卡点**：poe.ninja 接口直连 200 OK，真实采集闭环可用。

---

## 下个窗口的第一步

> 1. 扩展新站点插头：复制 `src/sites/_template.py` → 实现 fetch_raw/parse → `config/sites.yaml` 注册 → 离线单测。
> 2. 新插件自动被 `tests/test_contracts.py` 契约验收覆盖，无需改底座。
> 3. 真实采集闭环：`conda run -n EyeWizard python -m src.main --once --site poe_ninja`。
> 4. 异动告警模块可复用 `analyze()` 纯函数接口（传入 Connection 即出结果）。
