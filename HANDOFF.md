# HANDOFF.md — 进度交接单
<!-- 硬规则：本文件采用只覆写、不追加原则，严禁写成流水账，始终控制在 50 行以内。 -->

---

## 当前阶段与验证基线

- **阶段**：底座 + poe_ninja 插头（exchange + stash 双接口）+ 分析看板（多分类）全部验收通过，实盘闭环可用
- **环境**：Conda `EyeWizard` / Python 3.11
- **验证基线**：`conda run -n EyeWizard --no-capture-output python -m pytest`（230 passed，1 个 registry 断言过期待同步）

---

## 最近已完成产出

| 产出 | 说明 | 状态 |
|------|------|------|
| poe_ninja 多分类 | exchange 13 分类 + stash 6 传奇分类，`--category` / `--list-categories` CLI | ✅ |
| stash 解析修复 | 真实接口 core+lines 无顶层 items；dispatch 按 `items` 分流；`sparkLine` 大写 L 兼容 | ✅ |
| SQL 列名修复 | `extra` → `extra_json`，与 `storage.py` 真实表结构对齐 | ✅ |
| 分析看板增强 | 汇率锚定 Currency 不变量；`all` 跨类合并；同名不同底材追加 base_type | ✅ |

- stash `item_key` 优先取 `detailsId`（防同名不同底材覆盖）；`extra` 含 base_type/listing_count/corrupted/source_type
- 汇率看板与三轨换算基准永远固定从 `category='Currency'` 快照提取

---

## 当前卡点 / 待决事项

- **无阻塞卡点**：poe.ninja 接口直连 200 OK，真实采集闭环可用。
- **待同步**：`tests/test_registry.py::test_load_real_sites` 断言 `min_expected_records == 20`，config 已改 500，需单独授权修改。

---

## 下个窗口的第一步

> 1. 扩展新站点插头：复制 `src/sites/_template.py` → 实现 fetch_raw/parse → `config/sites.yaml` 注册 → 离线单测。
> 2. 新插件自动被 `tests/test_contracts.py` 契约验收覆盖，无需改底座。
> 3. 真实采集闭环：`conda run -n EyeWizard python -m src.main --once --site poe_ninja`。
> 4. 后台采集：`ew start` 启动无窗口进程，`ew ps` 查状态，`ew stop` 停止。
> 5. 异动告警模块可复用 `analyze()` 纯函数接口（传入 Connection 即出结果）。


