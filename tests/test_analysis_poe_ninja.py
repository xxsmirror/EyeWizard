"""PoE Ninja 价格分析模块离线单元测试。

全部使用 SQLite 内存库构造假数据，严禁触碰真实 data/eyewizard.db，严禁联网。
"""

import sqlite3
from datetime import timedelta

import pytest

from src.analysis.poe_ninja import (
    AnalysisResult,
    ChangeItem,
    ExchangeRate,
    PriceRecord,
    analyze,
    build_exchange_rates,
    compute_change_pct,
    find_baseline_record,
    generate_sparkline,
    open_readonly_db,
    render,
    _parse_window,
    _parse_ts,
)

# ─── 测试辅助 ───

LATEST_TS = "2026-12-18T14:33:03Z"
BASELINE_TS = "2026-12-17T14:30:00Z"  # 距 24h 目标约 3 分钟，在容差内


def _insert(conn, item_key, item_name, value, collected_at,
            site="poe_ninja", category="Currency"):
    """向测试数据库插入一条记录。"""
    conn.execute(
        "INSERT INTO records (site, category, item_key, item_name, value, unit, collected_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (site, category, item_key, item_name, value, "Divine Orb", collected_at),
    )


@pytest.fixture
def db_conn():
    """创建内存 SQLite 数据库并建表。"""
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE records ("
        "site TEXT, category TEXT, item_key TEXT, "
        "item_name TEXT, value REAL, unit TEXT, collected_at TEXT)"
    )
    yield conn
    conn.close()


def _seed_standard_data(conn):
    """填充标准测试数据：divine/exalted/chaos 各两条（最新+基准）。"""
    _insert(conn, "divine", "Divine Orb", 1.0, LATEST_TS)
    _insert(conn, "divine", "Divine Orb", 1.0, BASELINE_TS)
    _insert(conn, "exalted", "Exalted Orb", 0.003835, LATEST_TS)
    _insert(conn, "exalted", "Exalted Orb", 0.004, BASELINE_TS)
    _insert(conn, "chaos", "Chaos Orb", 0.05221, LATEST_TS)
    _insert(conn, "chaos", "Chaos Orb", 0.05, BASELINE_TS)
    conn.commit()


# ─── 1. 汇率倒算 ───

class TestBuildExchangeRates:
    """测试汇率倒算及倒算汇率涨跌幅。"""

    def test_basic_inversion(self):
        """1 Divine = 1/value Exalted / Chaos。"""
        latest = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.003835, "Divine Orb", LATEST_TS),
            "chaos": PriceRecord("chaos", "Chaos Orb", 0.05221, "Divine Orb", LATEST_TS),
        }
        baseline = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.004, "Divine Orb", BASELINE_TS),
            "chaos": None,
        }
        rates = build_exchange_rates(latest, baseline)
        assert len(rates) == 2
        # 1 / 0.003835 ≈ 260.77
        assert rates[0].rate == pytest.approx(260.77, rel=0.01)
        assert "Exalted" in rates[0].label
        assert rates[0].change_pct is not None
        # 1 / 0.05221 ≈ 19.15
        assert rates[1].rate == pytest.approx(19.15, rel=0.01)
        assert "Chaos" in rates[1].label
        assert rates[1].change_pct is None

    def test_missing_exalted(self):
        """缺失 exalted 记录时安全降级。"""
        latest = {"chaos": PriceRecord("chaos", "Chaos Orb", 0.05221, "Divine Orb", LATEST_TS)}
        baseline = {}
        rates = build_exchange_rates(latest, baseline)
        assert len(rates) == 2
        assert rates[0].rate == 0.0
        assert "N/A" in rates[0].label
        assert rates[0].change_pct is None

    def test_zero_value(self):
        """值为 0 时安全降级。"""
        latest = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.0, "Divine Orb", LATEST_TS),
            "chaos": PriceRecord("chaos", "Chaos Orb", 0.05221, "Divine Orb", LATEST_TS),
        }
        rates = build_exchange_rates(latest, {})
        assert "N/A" in rates[0].label
        assert rates[0].change_pct is None

    def test_rate_change_calculation(self):
        """验证倒算汇率的涨跌幅计算正确性。"""
        latest = {"exalted": PriceRecord("exalted", "Exalted Orb", 0.004, "Divine Orb", LATEST_TS)}
        baseline = {"exalted": PriceRecord("exalted", "Exalted Orb", 0.005, "Divine Orb", BASELINE_TS)}
        rates = build_exchange_rates(latest, baseline)
        assert rates[0].change_pct == pytest.approx(25.0, rel=0.01)


# ─── 2. 回溯窗口匹配 ───

class TestFindBaselineRecord:
    """测试回溯窗口精确匹配、容差内匹配、超出容差返回 N/A。"""

    def test_exact_match(self, db_conn):
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, BASELINE_TS)
        baseline = find_baseline_record(
            db_conn, "poe_ninja", "Currency", "exalted", BASELINE_TS, 30
        )
        assert baseline is not None
        assert baseline.value == 0.004

    def test_within_tolerance(self, db_conn):
        """容差内匹配：距目标 5 分钟。"""
        ts = "2026-12-17T14:35:00Z"
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, ts)
        baseline = find_baseline_record(
            db_conn, "poe_ninja", "Currency", "exalted", BASELINE_TS, 30
        )
        assert baseline is not None
        assert baseline.collected_at == ts

    def test_outside_tolerance(self, db_conn):
        """超出容差：距目标 60 分钟，容差 30 分钟。"""
        ts = "2026-12-17T15:30:00Z"
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, ts)
        baseline = find_baseline_record(
            db_conn, "poe_ninja", "Currency", "exalted", BASELINE_TS, 30
        )
        assert baseline is None

    def test_no_records(self, db_conn):
        baseline = find_baseline_record(
            db_conn, "poe_ninja", "Currency", "exalted", BASELINE_TS, 30
        )
        assert baseline is None


# ─── 3. 底价过滤与 item 筛选 ───

class TestAnalyzeFiltering:
    """测试 --min-value 低价过滤与 --item 筛选逻辑。"""

    def test_min_value_filters_low_price(self, db_conn):
        """底价过滤：chaos 价格低于阈值被过滤。"""
        _seed_standard_data(db_conn)
        db_conn.execute("UPDATE records SET value = 0.005 WHERE item_key = 'chaos'")
        db_conn.commit()
        result = analyze(db_conn, window_str="24h", min_value=0.01)
        chaos_items = [i for i in result.change_items if i.item_key == "chaos"]
        assert len(chaos_items) == 0

    def test_min_value_zero_no_filter(self, db_conn):
        """min_value=0 表示不过滤。"""
        _seed_standard_data(db_conn)
        result = analyze(db_conn, window_str="24h", min_value=0)
        chaos_items = [i for i in result.change_items if i.item_key == "chaos"]
        assert len(chaos_items) == 1

    def test_item_filter(self, db_conn):
        """--item 筛选：只返回匹配的通货。"""
        _seed_standard_data(db_conn)
        result = analyze(db_conn, window_str="24h", item_filter="chaos")
        assert all("chaos" in i.item_key for i in result.change_items)
        assert len(result.change_items) == 1

    def test_item_filter_ignore_top(self, db_conn):
        """指定 --item 时忽略 --top 限制。"""
        _seed_standard_data(db_conn)
        result = analyze(db_conn, window_str="24h", item_filter="chaos", top=1)
        assert len(result.change_items) == 1

    def test_top_limit(self, db_conn):
        """--top 限制返回条数。"""
        _seed_standard_data(db_conn)
        for i in range(5):
            _insert(db_conn, f"item-{i}", f"Item {i}", 0.1, LATEST_TS)
            _insert(db_conn, f"item-{i}", f"Item {i}", 0.1, BASELINE_TS)
        result = analyze(db_conn, window_str="24h", top=3)
        assert len(result.change_items) <= 3


# ─── 4. Sparkline 边界测试 ───

class TestGenerateSparkline:
    """测试 Sparkline 上升、下降、单点、横盘防除零。"""

    def test_rising(self):
        assert generate_sparkline([1, 2, 3, 4, 5, 6, 7, 8]) == "▁▂▃▄▅▆▇█"

    def test_falling(self):
        assert generate_sparkline([8, 7, 6, 5, 4, 3, 2, 1]) == "█▇▆▅▄▃▂▁"

    def test_single_point(self):
        assert generate_sparkline([5]) == "▄"

    def test_flat(self):
        """所有值相同，防除零。"""
        assert generate_sparkline([5, 5, 5, 5]) == "▄▄▄▄"

    def test_empty(self):
        assert generate_sparkline([]) == ""

    def test_two_points(self):
        assert generate_sparkline([1, 10]) == "▁█"


# ─── 5. 异常兜底 ───

class TestEdgeCases:
    """空库、缺失 exalted、基准价为 0 等异常兜底。"""

    def test_empty_db(self, db_conn):
        """空库：latest_ts 为 None，汇率与榜单均为空。"""
        result = analyze(db_conn, window_str="24h")
        assert result.latest_ts is None
        assert result.exchange_rates == []
        assert result.change_items == []

    def test_missing_exalted_in_analyze(self, db_conn):
        """analyze 中缺失 exalted：汇率看板降级，榜单仍正常。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS)
        _insert(db_conn, "divine", "Divine Orb", 1.0, BASELINE_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.05221, LATEST_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, BASELINE_TS)
        result = analyze(db_conn, window_str="24h")
        assert len(result.exchange_rates) == 2
        assert "N/A" in result.exchange_rates[0].label
        assert "Chaos" in result.exchange_rates[1].label
        assert any(i.item_key == "chaos" for i in result.change_items)

    def test_zero_baseline_value(self, db_conn):
        """基准价为 0：涨跌幅为 None，不报错。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS)
        _insert(db_conn, "divine", "Divine Orb", 1.0, BASELINE_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.003835, LATEST_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.0, BASELINE_TS)
        result = analyze(db_conn, window_str="24h", min_value=0)
        exalted_item = [i for i in result.change_items if i.item_key == "exalted"]
        assert len(exalted_item) == 1
        assert exalted_item[0].change_pct is None

    def test_single_snapshot(self, db_conn):
        """只有一次快照：汇率看板正常，榜单涨跌幅为 N/A。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.003835, LATEST_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.05221, LATEST_TS)
        result = analyze(db_conn, window_str="24h")
        assert result.latest_ts == LATEST_TS
        assert len(result.exchange_rates) == 2
        for rate in result.exchange_rates:
            assert rate.change_pct is None
        for item in result.change_items:
            assert item.change_pct is None


# ─── 6. 纯函数单元测试 ───

class TestComputeChangePct:
    def test_positive(self):
        assert compute_change_pct(0.004, 0.003) == pytest.approx(33.33, rel=0.01)

    def test_negative(self):
        assert compute_change_pct(0.003, 0.004) == pytest.approx(-25.0, rel=0.01)

    def test_zero_baseline(self):
        assert compute_change_pct(0.004, 0.0) is None

    def test_none_baseline(self):
        assert compute_change_pct(0.004, None) is None


class TestParseWindow:
    def test_minutes(self):
        assert _parse_window("30m") == timedelta(minutes=30)

    def test_hours(self):
        assert _parse_window("6h") == timedelta(hours=6)
        assert _parse_window("24h") == timedelta(hours=24)

    def test_invalid(self):
        with pytest.raises(ValueError):
            _parse_window("30x")


class TestParseTs:
    def test_valid(self):
        dt = _parse_ts("2026-12-18T14:33:03Z")
        assert dt is not None
        assert dt.year == 2026

    def test_invalid(self):
        assert _parse_ts("not-a-date") is None
        assert _parse_ts("") is None


# ─── 7. 只读连接 ───

class TestOpenReadonlyDb:
    def test_readonly_connection(self, tmp_path):
        """验证只读连接可读取数据。"""
        db_path = tmp_path / "test_readonly.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE test (id INTEGER, name TEXT)")
        conn.execute("INSERT INTO test VALUES (1, 'hello')")
        conn.commit()
        conn.close()

        ro_conn = open_readonly_db(db_path)
        row = ro_conn.execute("SELECT * FROM test").fetchone()
        assert row == (1, "hello")
        ro_conn.close()


# ─── 8. CLI 渲染冒烟测试 ───

class TestRender:
    def test_render_basic(self):
        """验证 render 输出包含关键元素。"""
        latest = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.003835, "Divine Orb", LATEST_TS),
            "chaos": PriceRecord("chaos", "Chaos Orb", 0.05221, "Divine Orb", LATEST_TS),
        }
        baseline = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.004, "Divine Orb", BASELINE_TS),
            "chaos": None,
        }
        rates = build_exchange_rates(latest, baseline)
        items = [
            ChangeItem(
                item_key="chaos", item_name="Chaos Orb",
                current_value=0.05221, baseline_value=0.05,
                change_pct=4.42, exalted_equivalent=13.6,
                sparkline="▃▄▅▆▇█",
            ),
        ]
        result = AnalysisResult(
            latest_ts=LATEST_TS, exchange_rates=rates, change_items=items,
        )
        output = render(result, utf8_ok=True, window_str="24h", min_value=0.01)
        assert "PoE Ninja" in output
        assert "Exalted" in output
        assert "Chaos" in output
        assert "汇率看板" in output
        assert "涨跌幅榜单" in output
        assert "▃▄▅▆▇█" in output

    def test_render_ascii_fallback(self):
        """ASCII 降级：Sparkline 字符替换为 ASCII。"""
        latest = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.003835, "Divine Orb", LATEST_TS),
            "chaos": PriceRecord("chaos", "Chaos Orb", 0.05221, "Divine Orb", LATEST_TS),
        }
        rates = build_exchange_rates(latest, {})
        items = [
            ChangeItem(
                item_key="chaos", item_name="Chaos Orb",
                current_value=0.05221, baseline_value=None,
                change_pct=None, exalted_equivalent=None,
                sparkline="▄▄▄▄",
            ),
        ]
        result = AnalysisResult(
            latest_ts=LATEST_TS, exchange_rates=rates, change_items=items,
        )
        output = render(result, utf8_ok=False, window_str="24h", min_value=0.01)
        assert "▄" not in output


# ─── 9. 端到端 analyze 冒烟测试 ───

class TestAnalyzeEndToEnd:
    def test_full_pipeline(self, db_conn):
        """端到端：标准数据 → analyze → 验证结果。"""
        _seed_standard_data(db_conn)
        result = analyze(db_conn, window_str="24h", tolerance=30, min_value=0, top=15, points=8)
        assert result.latest_ts == LATEST_TS
        assert len(result.exchange_rates) == 2
        assert len(result.change_items) == 2
        keys = {i.item_key for i in result.change_items}
        assert "divine" not in keys
        assert "exalted" in keys
        assert "chaos" in keys

    def test_sorting_valid_first(self, db_conn):
        """有涨跌幅的条目排在 N/A 条目前面。"""
        _seed_standard_data(db_conn)
        _insert(db_conn, "solo", "Solo Item", 0.1, LATEST_TS)
        result = analyze(db_conn, window_str="24h")
        assert result.change_items[-1].item_key == "solo"

    def test_exalted_equivalent(self, db_conn):
        """折合崇高石计算正确。"""
        _seed_standard_data(db_conn)
        result = analyze(db_conn, window_str="24h")
        chaos_item = [i for i in result.change_items if i.item_key == "chaos"][0]
        assert chaos_item.exalted_equivalent == pytest.approx(13.6, rel=0.01)

