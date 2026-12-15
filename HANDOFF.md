# HANDOFF.md — 进度交接单
<!-- 硬规则：本文件采用只覆写、不追加原则，严禁写成流水账，始终控制在 50 行以内。 -->

---

## 当前阶段与验证基线

- **阶段**：Phase 4 完成，poe_ninja 插头已实现并接入底座
- **环境**：Conda `EyeWizard` / Python 3.11
- **验证基线**：`conda run -n EyeWizard --no-capture-output pytest -v`（87 passed）

---

## 最近已完成产出

| Phase | 产出 | 状态 |
|-------|------|------|
| Phase 0~2B | 目录骨架 + 工具链 + 契约 + 配置 | ✅ |
| Phase 3A~3D | 底座全量（registry/validator/storage/http_client/notifier/scheduler/main） | ✅ 78 tests |
| Phase 4 | `poe_ninja.py` 插头实现 + `test_poe_ninja.py` 离线单测 | ✅ 9 tests |
| 配置更新 | `sites.yaml` 迁移至 poe2 API（Conquerors of Wraeclast） | ✅ |

---

## 当前卡点 / 待决事项

- poe.ninja 被 Cloudflare 保护，当前无 Cookie 可直连 API；`--once` 真实采集需先在浏览器过盾后写入 Cookie 文件。
- 样本数据已抓取至 `workspace/clean/poe_ninja_currency.json`（2KB）供离线解析验证。

---

## 下个窗口的第一步

> 1. 若需真实采集：浏览器打开 poe.ninja → 过 Cloudflare 验证 → 复制 Cookie → 写入 `data/cookies/poe_ninja.txt` → 配置 `sites.yaml` 的 `cookie_file`
> 2. 运行 `conda run -n EyeWizard python -m src.main --once --site poe_ninja` 验证真实采集闭环
> 3. 或扩展新站点插头（复制 `_template.py` 骨架 → 实现 fetch_raw/parse → 编写离线单测）