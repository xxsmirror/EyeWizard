# HANDOFF.md — 进度交接单
<!-- 硬规则：本文件采用只覆写、不追加原则，严禁写成流水账，始终控制在 50 行以内。 -->

---

## 当前阶段与验证基线

- **阶段**：Phase 3 全量完成（3A~3D），底座闭环已通
- **环境**：Conda `EyeWizard` / Python 3.11
- **验证基线**：`conda run -n EyeWizard --no-capture-output pytest -v`（78 passed）

---

## 最近已完成产出

| Phase | 产出 | 状态 |
|-------|------|------|
| Phase 0 | 目录骨架 + `.gitignore` + `.clineignore` | ✅ |
| Phase 1 | `tools/fetch_sample.py` + `tools/slim_json.py` | ✅ |
| Phase 2A | `AGENTS.md` + `HANDOFF.md` | ✅ |
| Phase 2B | `contracts.py` + `config/sites.yaml` | ✅ |
| Phase 3A | `registry.py` + `settings.yaml` + `.env.example` + `pyproject.toml` | ✅ 11 tests |
| Phase 3B | `validator.py` + `storage.py` (WAL) | ✅ 27 tests |
| Phase 3C | `http_client.py` + `notifier.py` | ✅ 21 tests |
| Phase 3D | `scheduler.py` + `main.py` (CLI 闭环) | ✅ 19 tests |
| Git | 仓库已初始化，首次提交完成 | ✅ |

---

## 当前卡点 / 待决事项

- `src/sites/poe_ninja.py` 仍为空占位，待实现真实插头逻辑。
- 尚无真实数据采集验证（需联网测试）。

---

## 下个窗口的第一步

> **Phase 4**：实现 `src/sites/poe_ninja.py` 真实插头（fetch_raw + parse），
> 用 `tools/fetch_sample.py` 抓样本 → `tools/slim_json.py` 瘦身 → 编写 `tests/test_poe_ninja.py` 离线解析单测。
> 开工前先读 `AGENTS.md` 路由表，按"新增网站插头"场景只读必要文件。