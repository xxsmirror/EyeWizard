# EyeWizard — 本地优先的通用底座 + 网站插头数据采集框架

> "通用底座 + 网站插头"：底座提供限速、发包、安检、存储、调度、通知能力；每接入一个新网站只需写一个插件文件 + 一段配置，**零底座改动**。

---

## 1. 数据流全景

```
CLI (src/main.py)
   │  加载 .env → settings.yaml → sites.yaml → 插件自动发现
   ▼
Scheduler（编排器）
   │  到期判断（interval / cooldown / 首跑）
   ▼
单站管道：fetch_raw ──► parse ──► validate_records ──► Storage / Notifier
   │             │          │            │
   │      SafeHttpClient   纯离线      安检不通过 → 记失败 + 告警
   │      (限速/重试/熔断)  解析       安检通过   → 批量写库 + 状态置 success
   ▼
RunReport → 控制台摘要（退出码 0/1）
```

**核心原则**：
- `fetch_raw`（联网）与 `parse`（离线）严格分离，parse 是纯函数，可完全离线单测。
- 所有时间统一 UTC aware，数据落库存 ISO-8601 定长格式。
- 单站失败不影响其他站点；任何异常都被捕获并转为 `RunReport`，绝不静默吞掉。

---

## 2. 目录结构

```
EyeWizard/
├── config/
│   ├── settings.yaml        # 全局底座配置（storage/http/logging/notifier/scheduler）
│   └── sites.yaml           # 站点注册表：每站开关 + 频率 + params（可变参数全在这里）
├── src/
│   ├── main.py              # 唯一 CLI 入口：python -m src.main
│   └── core/                # 通用底座（写插头不需要懂这里）
│       ├── contracts.py     # 契约：DataRecord / SiteConfig / SitePlugin / HttpClientProtocol
│       ├── registry.py      # 配置加载 + 插件自动发现 + 配置↔插件匹配
│       ├── http_client.py   # 安全发包器：域名级限速、指数退避重试、429/403 熔断、CF 盾检测
│       ├── validator.py     # 数据安检：逐条体检 + 整批裁决 + 软告警
│       ├── storage.py       # SQLite WAL 仓库：records + site_state 状态机
│       ├── notifier.py      # 通知出口：控制台 + Webhook（Fail-Safe，失败不阻断）
│       └── scheduler.py     # 核心编排：到期判断 → 单站管道 → 批量/循环调度
├── src/sites/               # 网站插头目录（自动发现，以 "_" 开头的文件被忽略）
│   ├── _template.py         # 黄金样板：新增插件的唯一参考范本（≤60 行）
│   └── poe_ninja.py         # 首站：poe.ninja PoE2 经济数据
├── tests/                   # 全量离线单测（95 passed，禁止联网）
│   ├── test_contracts.py    # 通用契约验收：自动覆盖未来所有插件
│   ├── test_poe_ninja.py    # 首站离线单测
│   └── fixtures/            # 1~2KB 脱敏迷你样本
├── tools/                   # fetch_sample.py（抓样本）/ slim_json.py（瘦身）
├── workspace/clean/         # 清洗后的样本数据
├── data/                    # SQLite 库 + Cookie（已 gitignore，敏感区）
└── logs/                    # 轮转日志（已 gitignore）
```

---

## 3. 插件契约（新增一个网站只需 3 步）

**契约定义**（`src/core/contracts.py`，插头与底座的唯一桥梁）：

| 类型 | 说明 |
|------|------|
| `DataRecord` | 统一输出：`site / category / item_key / item_name / value(float) / unit / collected_at(UTC) / extra(dict)` |
| `SiteConfig` | 站点运行配置：`name / enabled / interval_seconds / min_delay_seconds / jitter_seconds / timeout_seconds / min_expected_records / cookie_file / params` |
| `SitePlugin` | 抽象基类，子类必须声明 `site_name` 并实现 `fetch_raw` / `parse` |
| `HttpClientProtocol` | 插头拿到的客户端协议：`get_json(url, params=, headers=)`，插头无需了解底座实现 |

**新增站点流程**：

1. **复制样板**：`src/sites/_template.py` → `src/sites/<站点名>.py`
   - 类属性 `site_name` 必须与 `sites.yaml` 中的站点键一致（重复注册会立即报错）
   - `fetch_raw`：从 `config.params` 读可变参数调用 `client.get_json()`（缺关键参数抛 `ValueError`，严禁静默用默认值）
   - `parse`：纯离线解析，对照真实样本字段结构映射为 `DataRecord`；缺失/为 null 的价格等脏数据**防御性跳过**；`extra` 只保留高价值精简字段
2. **注册配置**：在 `config/sites.yaml` 的 `sites:` 下加一段（字段名写错会直接 `ValueError`，严禁静默忽略）
3. **写离线单测**：fake client 验证 `fetch_raw` 的 URL/params；fixture 验证 `parse` 输出；过 `validate_records` 安检 —— 新插件**自动**被 `tests/test_contracts.py` 契约验收覆盖。

**插件自动发现规则**（`registry.discover_plugins`）：扫描 `src/sites/`，忽略 `_` 前缀文件/目录；支持单文件与子包；仅收集 `SitePlugin` 具体子类；重复 `site_name` 立即抛错。

---

## 4. 配置说明

### 4.1 `config/settings.yaml`（全局底座，5 个分组）

| 分组 | 关键字段 | 默认 |
|------|---------|------|
| `storage` | `db_path` / `busy_timeout_ms` | `data/eyewizard.db` / 5000 |
| `http` | `max_retries` / `backoff_base_seconds` / `cooldown_seconds` / `proxy` | 2 / 1.5 / 1800 / null |
| `logging` | `level` / `log_file` / `max_bytes` / `backup_count` | INFO / logs/eyewizard.log / 5MB / 3 |
| `notifier` | `enabled` / `console` / `webhook_env_var` | true / true / `EYEWIZARD_WEBHOOK_URL` |
| `scheduler` | `tick_seconds`（循环模式心跳） | 10 |

### 4.2 `config/sites.yaml`（站点注册表）

每站合法字段即 `SiteConfig` 的全部字段；`params` 存放站点专属可变参数（接口地址、赛季、分类列表等），**代码中不写死常量**。首站 `poe_ninja` 当前配置：

```yaml
sites:
  poe_ninja:
    enabled: true
    interval_seconds: 900        # 采集间隔
    min_delay_seconds: 2.0       # 同域名最小请求间隔（+ jitter 随机抖动）
    min_expected_records: 20     # 安检硬底线：有效条数不得低于此值
    params:
      endpoint_url: "https://poe.ninja/poe2/api/economy/exchange/current/overview"
      league: "Conquerors of Wraeclast"
      overview_types: ["Currency"]
```

---

## 5. 使用流程

> 环境锁死：Python 3.11 + Conda 环境 `EyeWizard`，所有命令统一走
> `conda run -n EyeWizard --no-capture-output python ...`

### 5.1 常用命令

```powershell
# 查看所有站点配置与运行状态（插件实现情况 + 数据库状态）
python -m src.main --list

# 单次采集（按 interval 到期判断，未到期自动跳过）
python -m src.main --once

# 指定单站单次采集
python -m src.main --once --site poe_ninja

# 演练模式：真实联网抓取 + 清洗 + 安检，零写库，打印前 2 条预览
python -m src.main --once --site poe_ninja --dry-run

# 强制运行：跳过到期判断（仅 --once 可用）
python -m src.main --once --site poe_ninja --force

# 常驻循环：每 tick_seconds 扫一遍到期站点，Ctrl+C 优雅退出
python -m src.main --loop
```

### 5.2 环境变量（`.env`，参考 `.env.example`）

| 变量 | 用途 |
|------|------|
| `EYEWIZARD_WEBHOOK_URL` | 通知 Webhook 地址（失败/恢复/熔断时 POST JSON，Fail-Safe 不阻断主流程） |
| `EYEWIZARD_PROXY` | HTTP 代理（优先级高于 settings.yaml 的 `http.proxy`） |

### 5.3 运行报告解读

`RunReport.status` 取值：`success`（成功写库）/ `dry_run_ok`（演练通过）/ `skipped_not_due`（未到期）/ `skipped_cooldown`（熔断冷却中）/ `failed`（安检不过或异常）/ `cooldown`（熔断触发）。控制台图标：`+` 成功、`o` 演练、`>` 跳过、`|` 冷却、`X` 失败、`~` 演练不通过。进程退出码：任一站点 failed/cooldown 则为 1。

### 5.4 数据读取（SQLite）

`data/eyewizard.db`（WAL 模式）两张表：
- **records**：`site / category / item_key / item_name / value / unit / collected_at / extra_json`，双索引 `(site,item_key,time)` 与 `(site,category,time)` 支持历史曲线查询。
- **site_state**：站点状态机 —— `last_run_at / last_success_at / consecutive_failures / cooldown_until / last_status / last_error`，支撑到期判断、开机续跑与熔断恢复通知。

---

## 6. 安全与容错机制

| 层 | 机制 |
|----|------|
| **限速** | 按域名记录最后请求时间，间隔 = `min_delay_seconds + 随机 jitter`，防止触发站点风控 |
| **重试** | 网络错误/5xx 指数退避重试（`backoff_base × 2^n + 抖动`），重试耗尽抛 `TransientHttpError` |
| **熔断** | 429/403 或检测到 Cloudflare 人机盾立即熔断，进入 `cooldown_seconds` 冷却，冷却期跳过该站，到期自动恢复 |
| **安检** | 逐条体检（类型/非空/有限数/UTC 时间/extra 可序列化）+ 整批裁决（有效条数 ≥ `min_expected_records`、脏数据占比 ≤ 20%），软告警：重复键、条数骤降 |
| **状态机** | success 清零失败计数；失败累加 `consecutive_failures`，恢复成功时推送"恢复成功"通知 |
| **通知** | 控制台 + Webhook 双通道，任何通道失败只打印错误摘要（严禁泄露含 Token 的完整 URL） |
| **原子性** | 写库 + 状态更新单事务完成，异常整体回滚 |

---

## 7. 测试与开发规范

```powershell
# 全量离线测试（95 passed，严禁联网）
conda run -n EyeWizard --no-capture-output python -m pytest -v

# 新站点数据样本：抓取 → 瘦身到 workspace/clean/ → 复制脱敏版到 tests/fixtures/
python tools/fetch_sample.py
python tools/slim_json.py
```

- 代码注释与文档字符串统一简体中文；模块/配置键 `snake_case`；站点插头文件名与站点标识一致。
- 敏感信息（Cookie/Webhook/代理认证）零硬编码，一律走 `.env` 或 `config/`。
- 底座代码仅用 Python 标准库 + `httpx` + `pyyaml`（dev 依赖 `pytest`）。
- AI 协作入口与红线见 `AGENTS.md`；进度交接见 `HANDOFF.md`；架构避坑账本见 `docs/ARCHITECTURE.md`。

---

## 8. 当前进度

- **Phase 0~4 全部完成**：薄底座 + poe_ninja 首站插头全量验收通过（95 tests）。
- 真机实测：poe.ninja PoE2 API 直连 200 OK，单次采集 53 条有效记录（valid=53 / rejected=0）。
- 下一步按 `HANDOFF.md`：复制 `_template.py` 扩展新站点插头，契约测试自动护航。