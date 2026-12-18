# HANDOFF.md — 进度交接单
<!-- 硬规则：本文件采用只覆写、不追加原则，严禁写成流水账，始终控制在 50 行以内。 -->

---

## 当前阶段与验证基线

- **阶段**：Phase 0~4 底座 + poe_ninja 插头 + 分析模块 + 中文映射增强 + Slice 4 三轨/多基准全部验收通过
- **环境**：Conda `EyeWizard` / Python 3.11
- **验证基线**：`conda run -n EyeWizard --no-capture-output python -m pytest`（182 passed）

---

## 最近已完成产出

| 产出 | 说明 | 状态 |
|------|------|------|
| Phase 0~3D | 底座全量（registry/validator/storage/http_client/notifier/scheduler/main） | ✅ |
| Phase 4 | poe_ninja 插头（fetch_raw/parse）+ 契约验收 + 离线单测 | ✅ |
| Slice 1 | `src/analysis/poe_ninja.py` 价格看板 + 涨跌幅 + Sparkline + CLI | ✅ |
| Slice 2 | `ew.cmd` 快捷启动器 + `tools/sync_poe2db_zh.py` 中文映射同步工具 | ✅ |
| Slice 3 | 分析模块中文映射 + 等宽对齐 + 自适应小数 + `--en`/`--zh-map` CLI | ✅ |
| Slice 4 | 三角汇率看板 + 三轨并列榜单 + `--base` 多基准切换 + 防约分涨跌幅 | ✅ |

- 三角汇率：`1 神圣→崇高`、`1 神圣→混沌`、`1 混沌→崇高`（全量快照计算，不受 `--item`/`--min-value` 影响）
- 三轨榜单：`#` | `Item` | `Div` | `Chaos` | `Ex` | `Change` | `Trend`，激活基准列标 `*`
- `--base div/chaos/ex`（默认 div）：涨跌幅/走势线/底价过滤按各时间点基准通货独立折算
- 默认底价：div→0.01 / chaos→1.0 / ex→5.0，显式 `--min-value` 覆盖
- 基准缺失优雅降级，不崩溃

---

## 当前卡点 / 待决事项

- **无阻塞卡点**：poe.ninja 接口直连 200 OK，真实采集闭环可用。

---

## 下个窗口的第一步

> 1. 扩展新站点插头：复制 `src/sites/_template.py` → 实现 fetch_raw/parse → `config/sites.yaml` 注册 → 离线单测。
> 2. 新插件自动被 `tests/test_contracts.py` 契约验收覆盖，无需改底座。
> 3. 真实采集闭环：`conda run -n EyeWizard python -m src.main --once --site poe_ninja`。
> 4. 异动告警模块可复用 `analyze()` 纯函数接口（传入 Connection 即出结果）。


