# AGENTS.md — AI 入口路由总纲与红线

> 本文件是 AI 协作的唯一入口。新会话必须先读本文件，再按路由表只读必要文件。
> 项目定位：本地优先的"通用底座 + 网站插头"数据采集与监控框架。
> AI 仅用于开发/维护期产出确定性代码，运行期纯代码执行。

---

## 1. 环境锁死

| 项 | 值 |
|---|---|
| Python | 3.11（仅此版本，不使用系统 Python） |
| Conda 环境 | `EyeWizard`（写死不切换，其他环境一律拒绝） |
| 脚本执行 | `conda run -n EyeWizard --no-capture-output python <脚本>` |
| 单元测试 | `conda run -n EyeWizard --no-capture-output python -m pytest` |
| 编码 | 所有文件读写显式 `encoding="utf-8"`，stdout/stderr 须做 UTF-8 容错 |

---

## 2. 新会话启动铁律

1. **严禁**主动扫描整个代码库或执行全目录检索（`Get-ChildItem -Recurse`、`grep -r`、`rg` 等）。
2. **必须**先读 `HANDOFF.md` 确认当前进度与卡点。
3. 根据任务类型，按下方路由表**只读取必要文件**，读毕即停。
4. 读文件优先用 `read_files` 工具按路径精确读取，不要通配或枚举。
5. 单次对话只处理**一个任务单**，严禁自行扩展到未授权范围。

---

## 3. 任务最小阅读路由表

| 场景 | 仅允许读取 | 严禁读取/修改 |
|------|-----------|-------------|
| ① 新增网站插头 | `src/sites/_template.py`、`src/core/contracts.py`、`config/sites.yaml`、`tools/fetch_sample.py`、`tools/slim_json.py` | `src/core/` 除 `contracts.py` 外全部源码；其他 `src/sites/*.py` |
| ② 修复失效插头 | 目标插头文件、`src/core/contracts.py`、`tests/` 下对应测试 | 其他 `src/sites/*.py`；`src/core/` 除 `contracts.py` |
| ③ 升级通用底座 | 目标 `src/core/` 文件、`tests/test_contracts.py`、`docs/ARCHITECTURE.md` | `src/sites/` 下任何文件（底座变更须单独授权） |
| ④ 仅接手/同步进度 | `HANDOFF.md`、`AGENTS.md` | 全部代码与配置 |

**核心原则**：写插头的人不需要懂底座实现；改底座的人不需要读插头业务。
**目的**：最小化上下文窗口占用，避免无关代码污染推理链路。

---

## 4. 省 Token 与安全红线

- **物理屏蔽目录**（`.clineignore` 已拦截，AI 工具不可读）：
  - `workspace/raw/` — 原始脏数据，体积巨大，AI 绝对禁止读取
  - `data/` — SQLite 数据库与 Cookie 文件，含敏感信息
  - `logs/` — 运行日志，体积不可控
  - `.env` — 环境变量与密钥，泄露即安全事故
- **样本前置**：处理新网站数据前，必须先用 `tools/fetch_sample.py` 抓取、再用 `tools/slim_json.py` 瘦身，输出到 `workspace/clean/` 后才可读取。**严禁直接读取未裁剪的原始大文件**。
- **敏感信息零硬编码**：Cookie、Webhook、代理认证等一律走 `.env` 或 `config/`，代码中不得出现明文。
- **单次任务单范围施工**：严格按用户指定的文件列表施工，严禁擅自重构未授权文件。
- **测试样本隔离**：`tests/fixtures/` 仅存放 1~2KB 极简脱敏样本，严禁放入真实大文件。

---

## 5. 固定收工规则

当用户发出 **"验收通过，更新交接单收工"** 指令时：

1. **覆写** `HANDOFF.md`（不追加、不保留历史流水账）。
2. 清理已完成的历史细节，保持 **≤ 50 行**。
3. 更新"最近已完成产出"与"下个窗口的第一步"。
4. 确认无未清理的临时文件（系统临时目录中的测试文件须删除）。
5. 向用户汇报行数确认，确认两文件均未超限。

---

## 6. 代码与文档约定

- **注释语言**：代码注释与文档字符串统一使用简体中文，保持与项目风格一致。
- **命名规范**：Python 模块使用 `snake_case`；配置键使用 `snake_case`；站点插头文件名与站点标识一致（如 `poe_ninja.py`）。
- **配置分离**：可变参数（开关、频率、限速）一律放入 `config/` 目录，代码中不写死常量。
- **测试要求**：每个插头须有对应的离线单测（`tests/test_<site>.py`），测试样本放 `tests/fixtures/`，严禁联网。
- **文档温层**：`docs/ARCHITECTURE.md` 记录数据流边界与已否决的方案（避坑账本），仅在做架构决策时更新。
- **依赖纪律**：底座代码仅使用 Python 3.11 标准库；第三方依赖须在 `pyproject.toml` 声明并经用户审批后方可引入。
- **错误处理**：网络异常与解析失败须在插头层捕获并记录，禁止静默吞掉异常导致"抓空不报"。
- **插件自治**：每个插头文件自包含解析与字段映射逻辑，严禁跨插头共享可变状态。