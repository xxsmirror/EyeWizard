# DATA_FLOW.md — 核心数据流与执行流程

> 从 CLI 启动到数据落库的完整链路，以及各环节的数据形态变化。

---

## 1. 启动装配流程（所有模式共用）

```
python -m src.main [--list | --once | --loop] [--site X] [--dry-run] [--force]
   │
   ├─ 1. load_dotenv_file(.env)          # 轻量解析，setdefault 写入 os.environ
   ├─ 2. load_settings()                 # config/settings.yaml → AppSettings（缺失则全默认）
   ├─ 3. setup_logging()                 # 控制台 + RotatingFileHandler（UTF-8）
   ├─ 4. 校验 CLI 组合                    # --dry-run/--force 仅限 --once；--force 不能与 --loop 同用
   ├─ 5. load_site_configs()             # config/sites.yaml 严格校验 → dict[str, SiteConfig]
   ├─ 6. discover_plugins()              # 扫描 src/sites/ → dict[str, SitePlugin 子类]
   └─ 7. 资源装配（上下文管理器）          # Storage + SafeHttpClient + Notifier + Scheduler
```

`--site` 指定的站点若不在 `site_configs` 中，立即报错退出码 1。

---

## 2. 单次执行流程（--once）

```
Scheduler.run_once(target_site, dry_run, force)
   │
   ├─ 确定待跑站点列表：target_site 或全部 enabled 站点（顺序遍历）
   └─ for 每站：
        ├─ stop_event 已置位 → 中断遍历
        ├─ 站点未知 → RunReport(failed, unknown_site)
        └─ run_site(...)  单站管道（见第 4 节）
            └─ 任何未预期异常 → RunReport(failed, str(exc))，继续下一站
   │
   ▼
main._print_reports(reports) → 控制台摘要 + 退出码（任一 failed/cooldown 则 1）
```

## 3. 常驻循环流程（--loop）

```
注册 SIGINT/SIGTERM → stop_event
Scheduler.run_loop(target_site)
   │
   └─ while not stop_event.is_set():
        ├─ run_once(target_site)          # 每轮对到期站点跑单站管道
        ├─ logger.info 汇总各站 status/valid/rejected
        └─ stop_event.wait(tick_seconds)  # 心跳等待（默认 10s）
```

---

## 4. 单站管道详解（run_site）

```
run_site(site_name, dry_run, force)
   │
   ├─ 0. 前置检查：config/plugin 缺失 → failed
   ├─ 1. 到期判断（非 force 且非 dry_run 时）
   │      is_site_due():
   │        ├─ 无状态记录            → first_run（到期）
   │        ├─ 冷却期未过            → skipped_cooldown（跳过，不抓）
   │        ├─ 冷却已到期            → cooldown_expired（到期，自动恢复）
   │        ├─ 距上次运行 ≥ interval → interval_elapsed（到期）
   │        └─ 否则                  → not_yet_due（跳过）
   ├─ 2. 读取上次状态 previous_count（供安检"条数骤降"软告警）
   ├─ 3. client = http_client.for_site(config)     # 站点绑定视图（限速参数 + Cookie）
   ├─ 4. raw = plugin.fetch_raw(client, config)   # 【联网】原始数据
   ├─ 5. records = plugin.parse(raw, config)      # 【离线】纯函数 → list[DataRecord]
   ├─ 6. val_result = validate_records(records, config, previous_count)
   │
   ├─ [dry_run 分支] → dry_run_ok / dry_run_invalid（零写库，带前 2 条预览）
   │
   ├─ [安检通过分支]
   │    ├─ storage.save_batch_and_mark_success()   # 单事务：批量写 records + site_state=success
   │    ├─ 曾失败/熔断 → notifier.notify("恢复成功")
   │    └─ 软告警 → logger.warning
   │
   ├─ [安检失败分支] → storage.record_run_failure() + notify("采集失败", ERROR)
   │
   └─ [异常分支]
        ├─ CircuitBreakerTriggered → record_run_failure(cooldown_until=now+cooldown)
        │                            + notify("熔断触发") → status=cooldown
        ├─ TransientHttpError/HttpClientError → record_run_failure + 第 1/3/N 次节流告警
        └─ 其他 Exception → record_run_failure + 第 1/3/N 次节流告警
```

---

## 5. 数据形态演变（poe_ninja 首站实例）

| 阶段 | 数据形态 | 关键字段 |
|------|---------|---------|
| 抓取前 | `SiteConfig.params` | `endpoint_url / league / overview_types`（来自 sites.yaml） |
| fetch_raw 后 | `{overview_type: 原始JSON}`（每分类一次请求） | poe.ninja overview 响应 |
| parse 后 | `list[DataRecord]` | `site="poe_ninja"`、`category=overview_type`、`item_key=货币id`、`value=primaryValue`、`unit=primary 计价基准货币名`、`extra={volume, change_percent, max_volume_currency, max_volume_rate}` |
| 安检后 | `ValidationResult.valid_records`（脏数据剔除） | 硬底线：条数 ≥ 20、脏数据占比 ≤ 20% |
| 落库后 | `records` 表行 | `collected_at` 为定长 ISO-8601 UTC，`extra_json` 为紧凑 JSON |
| 汇报 | `RunReport` | `site / status / valid_count / rejected_count / warnings / error / preview_records` |

真实演习基线：`--once --site poe_ninja --dry-run` → 200 OK，valid=53 / rejected=0，零写库。

---

## 6. 站点状态机（site_state 表）

```
                    ┌─────────────┐
        首跑/到期 ──▶│  执行管道    │
                    └────┬────────┘
            ┌───────────┼────────────┐
            ▼           ▼            ▼
       安检通过      安检失败      熔断触发
     (写库+success) (failed)    (cooldown)
            │           │            │
            │      consecutive_failures += 1   consecutive_failures += 1
            │           │            │
            ▼           ▼            ▼
        success      failed       cooldown_until = now + cooldown_seconds
            │                        │
            └── 下次到期时 ───────────┤
                 │                   │ 冷却期内：is_site_due → skipped_cooldown（跳过）
                 │                   │ 冷却到期：cooldown_expired（自动恢复重跑）
                 ▼                   ▼
        曾失败/熔断后首次成功 → notifier "恢复成功"，计数清零
```

- `success`：清零 `consecutive_failures`、清空 `cooldown_until`。
- `failed`：累加失败计数，无冷却。
- `cooldown`：熔断专用状态，`cooldown_until` 之前所有运行直接跳过。

---

## 7. 失败分支与节流规则

| 触发条件 | 异常/状态 | 存储动作 | 通知动作 |
|---------|----------|---------|---------|
| 429 / 403 / CF 人机盾 | `CircuitBreakerTriggered` | `record_run_failure(cooldown_until=now+max(Retry-After, cooldown_seconds))` | "熔断触发"（ERROR） |
| 网络错误/超时/5xx 重试耗尽 | `TransientHttpError` | `record_run_failure` | 第 1 次、第 3 次、第 6 次…（`cf == 1 or cf % 3 == 0`）告警 |
| 安检不通过（条数不足/脏数据过多） | `ValidationResult.is_valid=False` | `record_run_failure` | "采集失败"（ERROR） |
| 插头/解析任何未知异常 | `Exception` | `record_run_failure` | 同上节流规则 |

**Fail-Safe 保证**：单站失败不影响其他站点；通知通道失败只打印摘要；写库与状态更新单事务原子（异常回滚）；任何异常最终都体现在 `RunReport` 与退出码上，绝不静默吞掉。

---

## 8. 演练模式（--dry-run）

- 真实联网抓取 + 清洗 + 安检，**零写库**（不落 records、不更新 site_state）。
- 输出 `dry_run_ok`（安检通过）或 `dry_run_invalid`（不通过，附前 3 条错误），并打印前 2 条有效记录预览。
- 用途：新插头上线前的真机验证（`python -m src.main --once --site poe_ninja --dry-run`）。

---

## 9. 运行报告与退出码

`RunReport.status` 取值与图标：

| status | 图标 | 含义 |
|--------|------|------|
| `success` | `+` | 安检通过并已写库 |
| `dry_run_ok` | `o` | 演练通过（零写库） |
| `dry_run_invalid` | `~` | 演练不通过 |
| `skipped_not_due` | `>` | 未到期，跳过 |
| `skipped_cooldown` | `\|` | 熔断冷却中，跳过 |
| `failed` | `X` | 安检不过或异常 |
| `cooldown` | `!` | 熔断触发 |

**进程退出码**：任一站点 `failed` / `cooldown` / `dry_run_invalid` 相关失败 → 1；全部成功或跳过 → 0。


