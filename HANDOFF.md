# HANDOFF.md — 进度交接单
<!-- 硬规则：本文件采用只覆写、不追加原则，严禁写成流水账，始终控制在 50 行以内。 -->

---

## 当前阶段与验证基线

- **阶段**：Phase 0~4 底座 + poe_ninja 插头 + 分析模块 + 中文映射增强 + Slice 4 三轨/多基准 + Slice 5 降噪/人话趋势标签 + Slice 6 无窗口后台启停 全部验收通过
- **环境**：Conda `EyeWizard` / Python 3.11
- **验证基线**：`conda run -n EyeWizard --no-capture-output python -m pytest`（210 passed）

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
| Slice 6 | `tools/daemon.py` 无窗口后台启停（start/stop/ps）+ `ew.cmd` 接入 + `.gitignore` 忽略 PID 文件 | ✅ |

- Slice 6 核心：`pythonw.exe` + `CREATE_NO_WINDOW` 无黑框启动；`ctypes` OpenProcess/GetExitCodeProcess 存活检测；`taskkill /T /F` 安全停止；PID 文件自动清理残留
- Slice 6 测试：12 个离线用例全 mock，覆盖首次启动/防重复/残留清理/ps 三态/stop 幂等

---

## 当前卡点 / 待决事项

- **无阻塞卡点**：poe.ninja 接口直连 200 OK，真实采集闭环可用。

---

## 下个窗口的第一步

> 1. 扩展新站点插头：复制 `src/sites/_template.py` → 实现 fetch_raw/parse → `config/sites.yaml` 注册 → 离线单测。
> 2. 新插件自动被 `tests/test_contracts.py` 契约验收覆盖，无需改底座。
> 3. 真实采集闭环：`conda run -n EyeWizard python -m src.main --once --site poe_ninja`。
> 4. 后台采集：`ew start` 启动无窗口进程，`ew ps` 查状态，`ew stop` 停止。
> 5. 异动告警模块可复用 `analyze()` 纯函数接口（传入 Connection 即出结果）。


