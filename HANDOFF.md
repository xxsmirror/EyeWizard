# HANDOFF.md — 进度交接单
<!-- 硬规则：本文件采用只覆写、不追加原则，严禁写成流水账，始终控制在 50 行以内。 -->

---

## 当前阶段与验证基线

- **阶段**：Phase 0~4 底座 + poe_ninja 插头 + 分析模块 + 中文映射增强 + Slice 4 三轨/多基准 + Slice 5 降噪/人话趋势标签 全部验收通过
- **环境**：Conda `EyeWizard` / Python 3.11
- **验证基线**：`conda run -n EyeWizard --no-capture-output python -m pytest`（198 passed）

---

## 最近已完成产出

| 产出 | 说明 | 状态 |
|------|------|------|
| Phase 0~3D | 底座全量（registry/validator/storage/http_client/notifier/scheduler/main） | ✅ |
| Phase 4 | poe_ninja 插头（fetch_raw/parse）+ 契约验收 + 离线单测 | ✅ |
| Slice 1 | `src/analysis/poe_ninja.py` 价格看板 + 涨跌幅 + CLI | ✅ |
| Slice 2 | `ew.cmd` 快捷启动器 + `tools/sync_poe2db_zh.py` 中文映射同步工具 | ✅ |
| Slice 3 | 分析模块中文映射 + 等宽对齐 + 自适应小数 + `--en`/`--zh-map` CLI | ✅ |
| Slice 4 | 三角汇率看板 + 三轨并列榜单 + `--base` 多基准切换 + 防约分涨跌幅 | ✅ |
| Slice 5 | 调度器 `skipped_not_due` 日志降级 debug + 榜单 Trend 列改人话标签 | ✅ |

- Trend 列：`format_trend_label()` 按 spread<1% 横盘 / pct±2%/±10% 缓涨跌急跌 / 震荡 判定，`--en` 切英文标签
- 调度器不变量：`success`/失败/熔断/恢复等状态日志级别与通知行为不变

---

## 当前卡点 / 待决事项

- **无阻塞卡点**：poe.ninja 接口直连 200 OK，真实采集闭环可用。

---

## 下个窗口的第一步

> 1. 扩展新站点插头：复制 `src/sites/_template.py` → 实现 fetch_raw/parse → `config/sites.yaml` 注册 → 离线单测。
> 2. 新插件自动被 `tests/test_contracts.py` 契约验收覆盖，无需改底座。
> 3. 真实采集闭环：`conda run -n EyeWizard python -m src.main --once --site poe_ninja`。
> 4. 异动告警模块可复用 `analyze()` 纯函数接口（传入 Connection 即出结果）。


