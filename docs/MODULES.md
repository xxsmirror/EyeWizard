# MODULES.md — 模块职责、输入、输出与对应文件

> 每个模块的"输入 → 处理 → 输出"边界。底座模块位于 `src/core/`，插头位于 `src/sites/`。

---

## 1. 模块总表

| 模块 | 文件 | 一句话职责 |
|------|------|-----------|
| CLI 入口层 | `src/main.py` | .env 加载、日志初始化、CLI 解析、资源装配 |
| 契约层 | `src/core/contracts.py` | 插头与底座的唯一桥梁（4 个核心类型） |
| 注册配置层 | `src/core/registry.py` | 全局配置加载 + 站点配置严格校验 + 插件自动发现 |
| HTTP 发包层 | `src/core/http_client.py` | 域名级限速、指数退避重试、429/403 熔断、CF 盾检测、Cookie 注入 |
| 安检层 | `src/core/validator.py` | 逐条体检 + 整批裁决 + 软告警（无状态纯函数） |
| 存储层 | `src/core/storage.py` | SQLite WAL 仓库：records 表 + site_state 状态机 |
| 通知层 | `src/core/notifier.py` | 控制台 + Webhook 双通道，Fail-Safe |
| 调度编排层 | `src/core/scheduler.py` | 到期判断 → 单站管道 → 批量/循环调度，产出 RunReport |
| 插头层 | `src/sites/*.py` | 单站业务：fetch_raw（联网）+ parse（离线） |
| 工具层 | `tools/fetch_sample.py`、`tools/slim_json.py` | 开发期样本抓取与大 JSON 瘦身（零依赖，不参与运行期） |
| 测试层 | `tests/` | 全量离线单测，契约测试自动覆盖未来所有插件 |

---

## 2. CLI 入口层 — `src/main.py`

- **职责**：轻量 `.env` 解析（跳过注释/空行、去引号、`setdefault`）、日志初始化（控制台 + RotatingFileHandler）、argparse CLI（`--list` / `--once` / `--loop` / `--site` / `--dry-run` / `--force`）、`--loop` 模式 SIGINT/SIGTERM 优雅退出、底座资源（Storage / SafeHttpClient / Notifier / Scheduler）装配。
- **输入**：命令行参数；`config/settings.yaml`、`config/sites.yaml`、`.env`。
- **输出**：控制台站点清单（`--list`）或 `RunReport` 摘要 + 进程退出码（0/1）。
- **关键函数**：`load_dotenv_file`、`setup_logging`、`_cmd_list`、`_print_reports`、`main`。

## 3. 契约层 — `src/core/contracts.py`

- **职责**：定义插头与底座之间的唯一桥梁，全部为不可变数据结构或抽象协议。
- **输入/输出**：无运行时 IO，是类型定义模块。
- **核心类型**：

| 类型 | 结构 | 说明 |
|------|------|------|
| `DataRecord` | `site / category / item_key / item_name / value / unit / collected_at(UTC) / extra(dict)` | 所有站点产出的统一记录（frozen dataclass） |
| `SiteConfig` | `name / enabled / interval_seconds / min_delay_seconds / jitter_seconds / timeout_seconds / min_expected_records / cookie_file / params` | 站点运行配置，由 sites.yaml 加载 |
| `SitePlugin` | 抽象基类，`site_name: ClassVar[str]` + `fetch_raw` / `parse` 两个抽象方法 | 插头必须实现 |
| `HttpClientProtocol` | `get_json(url, params=, headers=)` / `get_text(...)` | 插头拿到的客户端协议，无需了解底座实现 |

## 4. 注册配置层 — `src/core/registry.py`

- **职责**：① 加载 `settings.yaml` 为分组 dataclass（`AppSettings` 及 5 个子分组）；② 严格校验 `sites.yaml`（未知键名/非法类型抛 `ValueError`，严禁静默忽略）；③ 自动扫描 `src/sites/` 发现插件（忽略 `_` 前缀，支持单文件与子包，仅收集 `SitePlugin` 具体子类，重复 `site_name` 立即抛错）；④ 配置↔插件匹配（已启用但缺插件仅 `warnings.warn` 不崩溃）。
- **输入**：`config/settings.yaml`、`config/sites.yaml`、`src/sites/` 目录。
- **输出**：`AppSettings`、`dict[str, SiteConfig]`、`dict[str, SitePlugin 子类]`、`list[(SiteConfig, PluginClass)]`。
- **关键函数**：`load_settings`、`_build_group`、`load_site_configs`、`discover_plugins`、`_import_single_file`、`_import_subpackage`、`resolve_enabled_sites`。

## 5. HTTP 发包层 — `src/core/http_client.py`

- **职责**：安全发包——按域名记录最后请求时间做限速（间隔 = `min_delay_seconds + 随机 jitter`）；网络错误/5xx 指数退避重试（`backoff_base × 2^n + 抖动`），耗尽抛 `TransientHttpError`；429/403 或检测到 Cloudflare 人机盾立即抛 `CircuitBreakerTriggered`（熔断，由 scheduler 落冷却状态）；Cookie 文件注入；统一 User-Agent；代理优先级 `EYEWIZARD_PROXY` 环境变量 > settings.yaml。
- **输入**：`HttpSettings`（来自 settings.yaml）；`for_site(SiteConfig)` 产出的站点绑定视图 `_SiteClient`。
- **输出**：`get_json` → 解析后的 JSON；`get_text` → 响应文本。失败抛 `HttpClientError` / `TransientHttpError` / `CircuitBreakerTriggered`。
- **关键类**：`SafeHttpClient`（上下文管理）、`_SiteClient`（实现 `HttpClientProtocol`，绑定单站限速参数与 Cookie）。

## 6. 安检层 — `src/core/validator.py`

- **职责**：数据安检——逐条体检（类型/非空字符串、value 为有限数、collected_at 必须 UTC aware、extra 可 JSON 序列化）+ 整批裁决（有效条数 ≥ `min_expected_records`、脏数据占比 ≤ 20%）+ 软告警（重复 `(category, item_key)` 键、条数较上次骤降 < 50%）。
- **输入**：`list[DataRecord]`、`SiteConfig`、`previous_count`（上次成功条数，可选）。
- **输出**：`ValidationResult`（`is_valid / valid_records / rejected_count / errors / warnings`）。
- **关键函数**：`validate_records`、`_validate_single`。无状态纯函数，可完全离线测试。

## 7. 存储层 — `src/core/storage.py`

- **职责**：SQLite WAL 仓库——幂等建库建表（`records` + `site_state` 双表，双索引 `(site,item_key,time)` / `(site,category,time)`）；批量写入；**单事务原子**完成"写库 + 状态置 success"；失败记录（累加 `consecutive_failures`、写冷却截止）；站点状态读取与历史查询。全部时间 UTC aware + 定长 ISO-8601。
- **输入**：`db_path`、`busy_timeout_ms`（来自 settings.yaml）；`DataRecord` 列表；站点名与错误文本。
- **输出**：写入条数；`SiteState` 快照（`last_run_at / last_success_at / last_record_count / consecutive_failures / cooldown_until / last_status / last_error`）；`get_item_history` / `get_latest_records` 查询结果。
- **关键类/函数**：`Storage`（上下文管理）、`SiteState`、`save_records`、`save_batch_and_mark_success`、`record_run_failure`、`get_site_state`、`get_item_history`、`get_latest_records`。

## 8. 通知层 — `src/core/notifier.py`

- **职责**：统一通知出口——控制台通道 + Webhook 通道（URL 取自 `webhook_env_var` 环境变量）；Fail-Safe：任何通道失败只打印错误摘要（仅域名 + 异常类型，严禁泄露含 Token 的完整 URL），绝不向上抛异常。
- **输入**：`NotifierSettings`；`(title, message, level, site)` 通知请求。
- **输出**：`bool`（至少一个通道送达）；控制台行 / Webhook POST JSON。
- **关键类**：`Notifier`（上下文管理）、`notify`、`_console_notify`、`_webhook_notify`。

## 9. 调度编排层 — `src/core/scheduler.py`

- **职责**：核心编排——到期判断（首跑 / interval 到期 / 熔断冷却期跳过 / 冷却到期自动恢复）→ 单站管道（装配 client → fetch_raw → parse → validate → 写库或记失败 → 通知）→ 批量遍历（单站异常不影响后续）→ 循环调度（每 `tick_seconds` 一轮，`stop_event.wait` 等待，Ctrl+C 优雅退出）。
- **输入**：`AppSettings`、`Storage`、`SafeHttpClient`、`Notifier`、`site_configs`、`plugins`。
- **输出**：`list[RunReport]`（`site / status / valid_count / rejected_count / warnings / error / preview_records / elapsed_seconds`）。
- **关键类/函数**：`Scheduler`、`RunReport`、`is_site_due`、`run_site`、`run_once`、`run_loop`。

## 10. 插头层 — `src/sites/`

- **职责**：单站业务实现。每个插头 = 一个 `SitePlugin` 子类：`fetch_raw` 从 `config.params` 读可变参数调 `client.get_json()`（缺关键参数抛 `ValueError`，严禁静默用默认值）；`parse` 纯离线解析、脏数据防御性跳过，映射为 `DataRecord` 列表，`extra` 只保留高价值精简字段。文件名与站点标识一致；`site_name` 必须与 sites.yaml 站点键一致（重复注册立即报错）。
- **输入**：`HttpClientProtocol` + `SiteConfig`（fetch_raw）；原始数据 + `SiteConfig`（parse）。
- **输出**：`Any` 原始数据（fetch_raw）；`list[DataRecord]`（parse）。
- **现有文件**：`_template.py`（黄金样板，`_` 前缀不被注册器发现）、`poe_ninja.py`（首站：poe.ninja PoE2 经济数据，`{overview_type: 原始JSON}` → 货币价格记录，unit 取 primary 计价基准货币名）。

## 11. 工具层 — `tools/`

- **`fetch_sample.py`**：零依赖样本抓取——urllib 抓取 URL，自动解压 gzip/deflate、探测后缀与 charset，支持额外 header/Cookie 文件/代理，落盘 `workspace/raw/`，并提示下一步瘦身命令。**输入**：URL 及可选参数。**输出**：`workspace/raw/<名称>.json|.html`。
- **`slim_json.py`**：零依赖大 JSON 瘦身——对象数组贪心采样（覆盖最多字段 + null 填充优先）、纯标量数组截断、大映射字典裁剪、超长字符串截断，输出高保真合法迷你样本到 `workspace/clean/`。**输入**：JSON 文件 + 阈值参数。**输出**：瘦身 JSON + 裁剪明细。

## 12. 测试层 — `tests/`

- **职责**：全量离线单测（95 passed，严禁联网）。`test_contracts.py` 为通用契约验收，自动覆盖未来所有新插件；`test_poe_ninja.py` 验证首站 fetch_raw 参数与 parse 输出；其余按底座模块一一对应（registry / http_client / validator / storage / notifier / scheduler / main）。
- **输入**：`tests/fixtures/` 下 1~2KB 脱敏迷你样本 + fake client / fake transport。
- **输出**：pytest 结果。运行：`conda run -n EyeWizard --no-capture-output python -m pytest -v`。


