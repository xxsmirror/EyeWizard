# test_storage.py — SQLite WAL 仓库离线单测（全用 tmp_path）
"""覆盖：WAL 验证、原子写入、状态机、中文/extra/时区还原、Windows 释放。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.core.contracts import DataRecord
from src.core.storage import Storage, SiteState


@pytest.fixture
def db_path(tmp_path) -> Path:
    """临时数据库路径（绝对路径，脱离项目 data/）。"""
    return tmp_path / "test.db"


def _make_record(**kw) -> DataRecord:
    defaults = dict(
        site="poe_ninja",
        category="Currency",
        item_key="mirror",
        item_name="Mirror of Kalandra",
        value=500.0,
        unit="chaos",
        collected_at=datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
        extra={"league": "Standard", "note": "中文测试"},
    )
    defaults.update(kw)
    return DataRecord(**defaults)


class TestInitAndPragma:
    """初始化后验证 WAL 模式、表与索引。"""

    def test_wal_mode(self, db_path):
        with Storage(db_path) as s:
            mode = s._conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert mode.lower() == "wal"

    def test_tables_and_indexes(self, db_path):
        with Storage(db_path) as s:
            tables = {
                r[0] for r in s._conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            assert "records" in tables
            assert "site_state" in tables

            indexes = {
                r[0] for r in s._conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                ).fetchall()
            }
            assert "idx_records_site_item_time" in indexes
            assert "idx_records_site_cat_time" in indexes


class TestSaveAndRetrieve:
    """写入后正确还原（含中文、extra、UTC 时区）。"""

    def test_save_batch_and_mark_success(self, db_path):
        records = [
            _make_record(item_key="mirror", value=500.0),
            _make_record(item_key="exalted", value=120.0),
            _make_record(item_key="divine", value=300.0),
        ]
        with Storage(db_path) as s:
            count = s.save_batch_and_mark_success("poe_ninja", records)
            assert count == 3

            state = s.get_site_state("poe_ninja")
            assert state is not None
            assert state.last_status == "success"
            assert state.consecutive_failures == 0
            assert state.last_record_count == 3
            assert state.cooldown_until is None

    def test_get_item_history(self, db_path):
        records = [
            _make_record(item_key="mirror", collected_at=datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)),
            _make_record(item_key="mirror", collected_at=datetime(2025, 1, 2, 12, 0, 0, tzinfo=timezone.utc)),
        ]
        with Storage(db_path) as s:
            s.save_batch_and_mark_success("poe_ninja", records)

            history = s.get_item_history("poe_ninja", "mirror")
            assert len(history) == 2
            assert history[0].collected_at > history[1].collected_at
            assert history[0].collected_at.tzinfo is not None

    def test_get_latest_records_with_category(self, db_path):
        records = [
            _make_record(item_key="a", category="Currency"),
            _make_record(item_key="b", category="Flask"),
            _make_record(item_key="c", category="Currency"),
        ]
        with Storage(db_path) as s:
            s.save_batch_and_mark_success("poe_ninja", records)

            latest = s.get_latest_records("poe_ninja", category="Currency")
            assert len(latest) == 2
            assert all(r.category == "Currency" for r in latest)

    def test_chinese_and_extra_preserved(self, db_path):
        rec = _make_record(item_name="镜像卡", extra={"备注": "测试中文", "value": 42})
        with Storage(db_path) as s:
            s.save_batch_and_mark_success("poe_ninja", [rec])
            fetched = s.get_item_history("poe_ninja", "mirror")[0]
            assert fetched.item_name == "镜像卡"
            assert fetched.extra["备注"] == "测试中文"
            assert fetched.extra["value"] == 42
            assert fetched.collected_at.tzinfo is not None
class TestFailureStateMachine:
    """连续失败计数 → cooldown → 成功后清零。"""

    def test_consecutive_failures_accumulate(self, db_path):
        with Storage(db_path) as s:
            s.record_run_failure("poe_ninja", "error 1")
            state = s.get_site_state("poe_ninja")
            assert state.consecutive_failures == 1
            assert state.last_status == "failed"

            s.record_run_failure("poe_ninja", "error 2")
            state = s.get_site_state("poe_ninja")
            assert state.consecutive_failures == 2

    def test_cooldown_state(self, db_path):
        cooldown_end = datetime(2025, 1, 2, 0, 0, 0, tzinfo=timezone.utc)
        with Storage(db_path) as s:
            state = s.record_run_failure(
                "poe_ninja", "timeout", cooldown_until=cooldown_end
            )
            assert state.last_status == "cooldown"
            assert state.cooldown_until == cooldown_end

    def test_success_clears_failures_and_cooldown(self, db_path):
        cooldown_end = datetime(2025, 1, 2, 0, 0, 0, tzinfo=timezone.utc)
        with Storage(db_path) as s:
            s.record_run_failure("poe_ninja", "fail", cooldown_until=cooldown_end)
            state = s.get_site_state("poe_ninja")
            assert state.consecutive_failures == 1
            assert state.cooldown_until is not None

            s.save_batch_and_mark_success("poe_ninja", [_make_record()])
            state = s.get_site_state("poe_ninja")
            assert state.consecutive_failures == 0
            assert state.cooldown_until is None
            assert state.last_status == "success"

    def test_error_truncated_to_500(self, db_path):
        long_error = "x" * 600
        with Storage(db_path) as s:
            state = s.record_run_failure("poe_ninja", long_error)
            assert len(state.last_error) == 500


class TestContextManager:
    """上下文管理器正确关闭连接。"""

    def test_close_releases_file(self, db_path):
        s = Storage(db_path)
        s.__enter__()
        s.close()
        assert s._conn is None

    def test_with_statement(self, db_path):
        with Storage(db_path) as s:
            s.save_batch_and_mark_success("poe_ninja", [_make_record()])
        assert s._conn is None