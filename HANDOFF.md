# HANDOFF.md — 进度交接单
<!-- 硬规则：本文件采用只覆写、不追加原则，严禁写成流水账，始终控制在 50 行以内。 -->

---

## 当前阶段与验证基线

- **阶段**：Phase 0~4 薄底座 + poe_ninja 首站插头全部验收通过（Phase 4 修订版收工）
- **环境**：Conda `EyeWizard` / Python 3.11
- **验证基线**：`conda run -n EyeWizard --no-capture-output python -m pytest -v`（95 passed）
- **真机演习**：`python -m src.main --once --site poe_ninja --dry-run` → 200 OK，valid=53 / rejected=0，零写库

---

## 最近已完成产出

| Phase | 产出 | 状态 |
|-------|------|------|
| Phase 0~2B | 目录骨架 + 工具链 + 契约 + 配置 | ✅ |
| Phase 3A~3D | 底座全量（registry/validator/storage/http_client/notifier/scheduler/main） | ✅ |
| Phase 4（修订版） | poe_ninja 插头（fetch_raw/parse）+ 契约验收 + 离线单测 + `_template.py` 黄金样板 | ✅ 95 tests |

- 配置：`sites.yaml` 已迁移 poe2 API（`endpoint_url` + `league` + `overview_types: ["Currency"]`）
- 样本：`workspace/clean/poe_ninja_currency.json` → `tests/fixtures/`（脱敏迷你样本，离线解析依据）

---

## 当前卡点 / 待决事项

- **无阻塞卡点**：poe.ninja 接口实测直连 200 OK（Cloudflare 不再拦截，无需 Cookie 即可采集）。
- 环境备忘：`pytest` 已按 pyproject dev 依赖装回 EyeWizard 环境。

---

## 下个窗口的第一步

> 1. 扩展新站点插头：复制 `src/sites/_template.py` → 实现 `fetch_raw`/`parse` → `config/sites.yaml` 注册 → 编写离线单测（fake client 验证参数、fixture 验证解析、`validate_records` 安检）。
> 2. 新插件自动被 `tests/test_contracts.py` 契约验收覆盖，无需改底座。
> 3. 真实采集闭环已可用：`conda run -n EyeWizard python -m src.main --once --site poe_ninja`。