# storage.py — SQLite WAL 仓库（上下文管理 + 站点状态机）
"""基于 __file__ 锚定项目根；WAL 模式 + 原子事务；UTC 定长时间。"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.core.contracts import DataRecord

# 基于 __file__ 锚定项目根（不受 cwd 影响）
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

_DT_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _to_utc(dt: datetime) -> datetime:
    """转换为 UTC aware datetime。"""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _fmt_dt(dt: datetime) -> str:
    """UTC aware datetime → 定长 ISO-8601 字符串。"""
    return _to_utc(dt).strftime(_DT_FMT)


def _parse_dt(s: str | None) -> datetime | None:
    """定长 ISO-8601 字符串 → UTC aware datetime。"""
    if s is None:
        return None
    dt = datetime.strptime(s, _DT_FMT)
    return dt.replace(tzinfo=timezone.utc)


def _resolve_db_path(db_path: str | Path) -> Path:
    """相对路径解析到项目根下，绝对路径原样返回。"""
    p = Path(db_path)
    if not p.is_absolute():
        p = _PROJECT_ROOT / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


@dataclass(slots=True)
class SiteState:
    """站点运行状态快照。"""
    site: str
    last_run_at: datetime | None
    last_success_at: datetime | None
    last_record_count: int
    consecutive_failures: int
    cooldown_until: datetime | None
    last_status: str  # "never" | "success" | "failed" | "cooldown"
    last_error: str | None
    updated_at: datetime

class Storage:
    """SQLite WAL 仓库：支持上下文管理，自动建库建表。"""

    def __init__(
        self,
        db_path: str | Path = "data/eyewizard.db",
        busy_timeout_ms: int = 5000,
    ) -> None:
        self._db_path = _resolve_db_path(db_path)
        self._busy_timeout_ms = busy_timeout_ms
        self._conn: sqlite3.Connection | None = None

    # ── 生命周期 ──────────────────────────────────────────

    def __enter__(self) -> "Storage":
        self._conn = sqlite3.connect(str(self._db_path))
        self._conn.execute(f"PRAGMA busy_timeout = {self._busy_timeout_ms}")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        self._conn.execute("PRAGMA foreign_keys = ON")
        self.init_db()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # ── 建库建表（幂等）────────────────────────────────────

    def init_db(self) -> None:
        """幂等建表与建索引。"""
        assert self._conn is not None
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS records (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                site        TEXT    NOT NULL,
                category    TEXT    NOT NULL,
                item_key    TEXT    NOT NULL,
                item_name   TEXT    NOT NULL,
                value       REAL    NOT NULL,
                unit        TEXT    NOT NULL,
                collected_at TEXT   NOT NULL,
                extra_json  TEXT    NOT NULL DEFAULT '{}'
            );

            CREATE INDEX IF NOT EXISTS idx_records_site_item_time
                ON records (site, item_key, collected_at DESC);

            CREATE INDEX IF NOT EXISTS idx_records_site_cat_time
                ON records (site, category, collected_at DESC);

            CREATE TABLE IF NOT EXISTS site_state (
                site                TEXT    PRIMARY KEY,
                last_run_at         TEXT,
                last_success_at     TEXT,
                last_record_count   INTEGER NOT NULL DEFAULT 0,
                consecutive_failures INTEGER NOT NULL DEFAULT 0,
                cooldown_until      TEXT,
                last_status         TEXT    NOT NULL DEFAULT 'never',
                last_error          TEXT,
                updated_at          TEXT    NOT NULL
            );
        """)
        self._conn.commit()
    # ── 核心写入 ──────────────────────────────────────────

    def save_records(self, records: list[DataRecord]) -> int:
        """批量写入记录，返回写入条数。"""
        assert self._conn is not None
        rows = [(
            r.site, r.category, r.item_key, r.item_name,
            float(r.value), r.unit, _fmt_dt(r.collected_at),
            json.dumps(r.extra, ensure_ascii=False, separators=(",", ":")),
        ) for r in records]
        self._conn.executemany(
            "INSERT INTO records (site, category, item_key, item_name, "
            "value, unit, collected_at, extra_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        self._conn.commit()
        return len(rows)

    def save_batch_and_mark_success(
        self,
        site: str,
        records: list[DataRecord],
        run_at: datetime | None = None,
    ) -> int:
        """单事务原子完成：批量写入 + 更新 site_state 为 success。"""
        assert self._conn is not None
        run_at = run_at or datetime.now(timezone.utc)
        now_str = _fmt_dt(run_at)

        try:
            rows = [(
                r.site, r.category, r.item_key, r.item_name,
                float(r.value), r.unit, _fmt_dt(r.collected_at),
                json.dumps(r.extra, ensure_ascii=False, separators=(",", ":")),
            ) for r in records]
            self._conn.executemany(
                "INSERT INTO records (site, category, item_key, item_name, "
                "value, unit, collected_at, extra_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            self._conn.execute(
                "INSERT INTO site_state (site, last_run_at, last_success_at, "
                "last_record_count, consecutive_failures, cooldown_until, "
                "last_status, last_error, updated_at) "
                "VALUES (?, ?, ?, ?, 0, NULL, 'success', NULL, ?) "
                "ON CONFLICT(site) DO UPDATE SET "
                "last_run_at=excluded.last_run_at, "
                "last_success_at=excluded.last_success_at, "
                "last_record_count=excluded.last_record_count, "
                "consecutive_failures=0, "
                "cooldown_until=NULL, "
                "last_status='success', "
                "last_error=NULL, "
                "updated_at=excluded.updated_at",
                (site, now_str, now_str, len(records), now_str),
            )
            self._conn.commit()
            return len(rows)
        except Exception:
            self._conn.rollback()
            raise

    def record_run_failure(
        self,
        site: str,
        error: str,
        *,
        cooldown_until: datetime | None = None,
        run_at: datetime | None = None,
    ) -> SiteState:
        """记录一次失败：累加 consecutive_failures，状态转为 cooldown/failed。"""
        assert self._conn is not None
        run_at = run_at or datetime.now(timezone.utc)
        now_str = _fmt_dt(run_at)
        err_trunc = (error or "")[:500]
        status = "cooldown" if cooldown_until else "failed"
        cooldown_str = _fmt_dt(cooldown_until) if cooldown_until else None

        try:
            self._conn.execute(
                "INSERT INTO site_state (site, last_run_at, last_success_at, "
                "last_record_count, consecutive_failures, cooldown_until, "
                "last_status, last_error, updated_at) "
                "VALUES (?, ?, NULL, 0, 1, ?, ?, ?, ?) "
                "ON CONFLICT(site) DO UPDATE SET "
                "last_run_at=excluded.last_run_at, "
                "last_record_count=0, "
                "consecutive_failures=consecutive_failures + 1, "
                "cooldown_until=excluded.cooldown_until, "
                "last_status=excluded.last_status, "
                "last_error=excluded.last_error, "
                "updated_at=excluded.updated_at",
                (site, now_str, cooldown_str, status, err_trunc, now_str),
            )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

        state = self.get_site_state(site)
        assert state is not None
        return state
    # ── 核心读取 ──────────────────────────────────────────

    def get_site_state(self, site: str) -> SiteState | None:
        """读取站点状态。"""
        assert self._conn is not None
        row = self._conn.execute(
            "SELECT site, last_run_at, last_success_at, last_record_count, "
            "consecutive_failures, cooldown_until, last_status, last_error, "
            "updated_at FROM site_state WHERE site = ?",
            (site,),
        ).fetchone()
        if row is None:
            return None
        return SiteState(
            site=row[0],
            last_run_at=_parse_dt(row[1]),
            last_success_at=_parse_dt(row[2]),
            last_record_count=row[3],
            consecutive_failures=row[4],
            cooldown_until=_parse_dt(row[5]),
            last_status=row[6],
            last_error=row[7],
            updated_at=_parse_dt(row[8]) or datetime.now(timezone.utc),
        )

    def get_item_history(
        self,
        site: str,
        item_key: str,
        *,
        limit: int = 100,
    ) -> list[DataRecord]:
        """按 collected_at 倒序返回某 item 的历史记录。"""
        assert self._conn is not None
        rows = self._conn.execute(
            "SELECT site, category, item_key, item_name, value, unit, "
            "collected_at, extra_json FROM records "
            "WHERE site = ? AND item_key = ? "
            "ORDER BY collected_at DESC LIMIT ?",
            (site, item_key, limit),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def get_latest_records(
        self,
        site: str,
        *,
        category: str | None = None,
        limit: int = 100,
    ) -> list[DataRecord]:
        """返回站点最近记录，可选按 category 过滤。"""
        assert self._conn is not None
        if category is not None:
            rows = self._conn.execute(
                "SELECT site, category, item_key, item_name, value, unit, "
                "collected_at, extra_json FROM records "
                "WHERE site = ? AND category = ? "
                "ORDER BY collected_at DESC LIMIT ?",
                (site, category, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT site, category, item_key, item_name, value, unit, "
                "collected_at, extra_json FROM records "
                "WHERE site = ? ORDER BY collected_at DESC LIMIT ?",
                (site, limit),
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    # ── 内部辅助 ──────────────────────────────────────────

    @staticmethod
    def _row_to_record(row: tuple) -> DataRecord:
        return DataRecord(
            site=row[0],
            category=row[1],
            item_key=row[2],
            item_name=row[3],
            value=row[4],
            unit=row[5],
            collected_at=_parse_dt(row[6]),
            extra=json.loads(row[7]) if row[7] else {},
        )