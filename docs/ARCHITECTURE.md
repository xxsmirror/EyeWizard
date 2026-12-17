# ARCHITECTURE.md — 整体架构与模块关系

> 项目定位：本地优先的"通用底座 + 网站插头"数据采集与监控框架。
> 底座提供限速、发包、安检、存储、调度、通知能力；每接入一个新网站只需写一个插件文件 + 一段配置，**零底座改动**。
> 本文档记录整体架构、模块关系、数据流边界与已沉淀的设计红线（避坑账本）。

---

## 1. 分层架构总览

```
┌─────────────────────────────────────────────────────────────────────┐
│  CLI 入口层        src/main.py                                      │
│  .env 加载 / 日志初始化 / argparse / 信号处理 / 资源装配           │
└──────────────────────────────┬──────────────────────────────────────┘
                               │ 装配并注入
┌──────────────────────────────▼──────────────────────────────────────┐
│  调度编排层        src/core/scheduler.py                             │
│  到期判断 → 单站管道 → 批量/循环调度 → RunReport                    │
└───┬───────────────┬───────────────┬───────────────┬────────────────┘
    │               │               │               │
┌───▼───────┐ ┌─────▼──────┐ ┌──────▼───────┐ ┌─────▼────────┐
│ 注册配置层│ │ HTTP 发包层│ │ 安检层       │ │ 存储层       │
│ registry  │ │http_client │ │ validator   │ │ storage      │
│           │ │            │ │             │ │              │
│ settings/ │ │ 限速/重试/ │ │ 逐条体检 +  │ │ SQLite WAL:  │
│ sites 加载│ │ 熔断/Cookie│ │ 整批裁决    │ │ records +    │
│ 插件发现  │ │            │ │             │ │ site_state   │
└───────────┘ └────────────┘ └─────────────┘ └──────────────┘
                                                    ▲
┌───────────────────────────────────────────────────┘
│  插头层（业务边界）      src/sites/*.py
│  fetch_raw（联网） + parse（纯离线）→ DataRecord
└─────────────────────────────────────────────────────────────────────┘
                               │
┌──────────────────────────────▼──────────────────────────────────────┐
│  通知层        src/core/notifier.py（控制台 + Webhook，Fail-Safe）   │
└─────────────────────────────────────────────────────────────────────┘
```

---

## 2. 模块关系（依赖方向）

| 模块 | 直接依赖 | 被谁依赖 | 关系说明 |
|------|---------|---------|---------|
| `src/main.py` | registry / storage / http_client / notifier / scheduler | 终端用户 | 唯一 CLI 入口，只做装配，不含业务逻辑 |
| `scheduler` | contracts / http_client / validator / storage / notifier | main | 核心编排器，串联整条管道 |
| `registry` | contracts（仅类型引用） | main / scheduler | 配置加载 + 插件自动发现，main 专用 |
| `http_client` | contracts（SiteConfig） | scheduler | 通过 `for_site()` 向插头注入站点绑定视图 |
| `validator` | contracts | scheduler | 无状态纯函数，可独立测试 |
| `storage` | contracts（DataRecord） | scheduler / main(--list) | SQLite 仓库，唯一持久化出口 |
| `notifier` | 无（仅依赖 settings） | scheduler | 通知出口，任何失败不阻断主流程 |
| `sites/*` | contracts | scheduler（经 registry 发现） | 业务插头，只认契约不认底座实现 |
| `tools/*` | 无（零依赖） | 开发者 | 样本抓取/瘦身，不参与运行期 |

**关键边界**：
- 插头层 ↔ 底座之间**只**通过 `contracts.py` 的四个类型（`DataRecord` / `SiteConfig` / `SitePlugin` / `HttpClientProtocol`）通信，插头不 import 底座任何实现模块。
- `scheduler` 是唯一同时持有 storage / http_client / notifier 的模块，其余模块互不感知。
- `registry` 与 `scheduler` 解耦：main 先完成发现，再以字典注入 scheduler。

---

## 3. 六大设计原则

1. **fetch_raw 与 parse 严格分离**：联网抓取与离线解析是两个独立方法；`parse` 是纯函数（无任何网络/文件 IO），可用 fixture 完全离线单测。
2. **契约唯一桥梁**：插头与底座之间只认 `contracts.py`；`HttpClientProtocol` 让插头拿到客户端而不了解底座实现。
3. **插件自治**：每个插头文件自包含解析与字段映射逻辑，严禁跨插头共享可变状态；新增站点 = 复制 `_template.py` + 注册 `sites.yaml` + 离线单测，零底座改动。
4. **配置分离**：所有可变参数（开关、频率、限速、接口地址、赛季）全部在 `config/`，代码中不写死常量；配置字段名写错直接 `ValueError`，严禁静默忽略。
5. **Fail-Safe 分层**：通知失败不阻断采集；安检不过不写脏数据；单站失败不影响其他站点；任何异常都被捕获并转为 `RunReport`，绝不静默吞掉。
6. **时间统一 UTC aware**：所有时间内部 UTC，落库存定长 ISO-8601（`%Y-%m-%dT%H:%M:%SZ`）。

---

## 4. 数据流边界（层间通信结构）

| 边界 | 输入结构 | 输出结构 | 说明 |
|------|---------|---------|------|
| main → scheduler | `AppSettings` / `SiteConfig` 字典 / 插件类字典 | `list[RunReport]` | 装配完成后只调 `run_once` / `run_loop` |
| scheduler → 插头 | `client: HttpClientProtocol` + `config: SiteConfig` | `raw: Any` → `list[DataRecord]` | 插头的两个抽象方法即管道两半 |
| 插头 → validator | `list[DataRecord]` + `SiteConfig` | `ValidationResult` | validator 无状态，不回传原始数据 |
| validator → storage | `ValidationResult.valid_records` | 写入条数 / `SiteState` | 写库与状态更新在**单事务**内原子完成 |
| scheduler → notifier | `(title, message, level, site)` 纯文本 | 无返回依赖 | 通知是旁路，失败仅打印摘要 |
| scheduler → main | `RunReport(site/status/valid_count/rejected_count/warnings/error/preview_records)` | 控制台摘要 + 退出码 | 唯一的对外汇报结构 |

---

## 5. 目录结构 ↔ 模块映射

```
EyeWizard/
├── config/
│   ├── settings.yaml        # 全局底座配置（storage/http/logging/notifier/scheduler 5 分组）
│   └── sites.yaml           # 站点注册表：每站开关 + 频率 + params
├── src/
│   ├── main.py              # CLI 入口层
│   ├── core/                # 通用底座（写插头不需要懂这里）
│   │   ├── contracts.py     # 契约层：DataRecord / SiteConfig / SitePlugin / HttpClientProtocol
│   │   ├── registry.py      # 注册配置层：settings 加载 + sites 校验 + 插件自动发现
│   │   ├── http_client.py   # HTTP 发包层：限速 / 重试 / 熔断 / Cookie 注入
│   │   ├── validator.py     # 安检层：逐条体检 + 整批裁决 + 软告警
│   │   ├── storage.py       # 存储层：SQLite WAL（records + site_state 状态机）
│   │   ├── notifier.py      # 通知层：控制台 + Webhook 双通道
│   │   └── scheduler.py     # 调度编排层：到期判断 → 单站管道 → 批量/循环
│   └── sites/               # 插头层（自动发现，`_` 前缀文件被忽略）
│       ├── _template.py     # 黄金样板（唯一参考范本）
│       └── poe_ninja.py     # 首站：poe.ninja PoE2 经济数据
├── tools/                   # fetch_sample.py（抓样本）/ slim_json.py（瘦身）
├── tests/                   # 全量离线单测（95 passed，禁止联网）
├── workspace/clean/         # 清洗后样本（AI 开发期数据）
├── data/                    # SQLite 库 + Cookie（敏感区，已屏蔽）
└── logs/                    # 轮转日志（已屏蔽）
```

---

## 6. 依赖纪律

- 底座代码仅使用 Python 3.11 标准库 + `httpx` + `pyyaml`；dev 依赖仅 `pytest`（见 `pyproject.toml`）。
- 第三方依赖引入须经用户审批。

---

## 7. 避坑账本（设计红线 / 已否决做法）

以下为从代码与 `AGENTS.md` 红线沉淀的"被否决的做法"，新代码不得回退：

| # | 已否决做法 | 替代方案 |
|---|-----------|---------|
| 1 | `parse` 内做网络/文件 IO | fetch_raw/parse 分离，parse 保持纯函数 |
| 2 | 配置字段名写错静默忽略 | `registry.load_site_configs` 遇未知键/非法类型直接 `ValueError` |
| 3 | 插头缺关键参数时静默用默认值 | `fetch_raw` 缺 `endpoint_url`/`league` 等立即抛 `ValueError` |
| 4 | 异常被静默吞掉导致"抓空不报" | 网络/解析异常在插头层捕获；scheduler 全量捕获转 `RunReport` |
| 5 | 插头之间共享可变状态 | 插件自治，每文件自包含 |
| 6 | 敏感信息（Cookie/Webhook/代理）硬编码 | 一律走 `.env` 或 `config/`；Webhook 失败日志只打印域名 |
| 7 | 安检不过也写库 | 安检失败走 `record_run_failure`，零写入 |
| 8 | 写库与状态更新分两次提交 | `save_batch_and_mark_success` 单事务原子完成，异常回滚 |
| 9 | 裸时间（naive datetime）入库 | 全链路 UTC aware + 定长 ISO-8601 |
| 10 | 通知失败向上抛异常阻断采集 | Notifier Fail-Safe，任何通道失败仅打印错误摘要 |


