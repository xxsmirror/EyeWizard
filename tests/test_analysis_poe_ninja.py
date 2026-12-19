"""PoE Ninja 价格分析模块离线单元测试。

全部使用 SQLite 内存库构造假数据，严禁触碰真实 data/eyewizard.db，严禁联网。
"""

import json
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
    format_trend_label,
    generate_sparkline,
    load_zh_map,
    open_readonly_db,
    pad_left,
    pad_right,
    render,
    translate_name,
    _format_price,
    _format_base_price,
    _parse_window,
    _parse_ts,
    display_width,
    fetch_all_categories,
    fetch_category_snapshot_count,
)

# ─── 测试辅助 ───

LATEST_TS = "2026-12-18T14:33:03Z"
BASELINE_TS = "2026-12-17T14:30:00Z"  # 距 24h 目标约 3 分钟，在容差内


def _insert(conn, item_key, item_name, value, collected_at,
            site="poe_ninja", category="Currency", extra=None):
    """向测试数据库插入一条记录。"""
    extra_json = json.dumps(extra, ensure_ascii=False) if extra else None
    conn.execute(
        "INSERT INTO records (site, category, item_key, item_name, value, unit, collected_at, extra_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (site, category, item_key, item_name, value, "Divine Orb", collected_at, extra_json),
    )


@pytest.fixture
def db_conn():
    """创建内存 SQLite 数据库并建表。"""
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE records ("
        "site TEXT, category TEXT, item_key TEXT, "
        "item_name TEXT, value REAL, unit TEXT, collected_at TEXT, extra_json TEXT)"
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
    """测试三角汇率倒算及倒算汇率涨跌幅。"""

    def test_basic_inversion(self):
        """1 Divine = 1/value Exalted / Chaos；1 Chaos = chaos/exalted Exalted。"""
        latest = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.003835, "Divine Orb", LATEST_TS),
            "chaos": PriceRecord("chaos", "Chaos Orb", 0.05221, "Divine Orb", LATEST_TS),
        }
        baseline = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.004, "Divine Orb", BASELINE_TS),
            "chaos": None,
        }
        rates = build_exchange_rates(latest, baseline)
        assert len(rates) == 3
        # 1 / 0.003835 ≈ 260.77
        assert rates[0].rate == pytest.approx(260.77, rel=0.01)
        assert "Exalted" in rates[0].label
        assert rates[0].change_pct is not None
        # 1 / 0.05221 ≈ 19.15
        assert rates[1].rate == pytest.approx(19.15, rel=0.01)
        assert "Chaos" in rates[1].label
        assert rates[1].change_pct is None
        # 1 Chaos = chaos_val / exalted_val Exalted ≈ 13.62
        assert rates[2].rate == pytest.approx(0.05221 / 0.003835, rel=0.01)
        assert "Chaos" in rates[2].label
        assert "Exalted" in rates[2].label

    def test_missing_exalted(self):
        """缺失 exalted 记录时安全降级。"""
        latest = {"chaos": PriceRecord("chaos", "Chaos Orb", 0.05221, "Divine Orb", LATEST_TS)}
        baseline = {}
        rates = build_exchange_rates(latest, baseline)
        assert len(rates) == 3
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

    def test_triangle_rate_change(self):
        """验证 1 Chaos = ? Exalted 的历史涨跌幅计算。"""
        latest = {
            "chaos": PriceRecord("chaos", "Chaos Orb", 0.06, "Divine Orb", LATEST_TS),
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.004, "Divine Orb", LATEST_TS),
        }
        baseline = {
            "chaos": PriceRecord("chaos", "Chaos Orb", 0.03, "Divine Orb", BASELINE_TS),
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.004, "Divine Orb", BASELINE_TS),
        }
        rates = build_exchange_rates(latest, baseline)
        # 当前：0.06 / 0.004 = 15.0；历史：0.03 / 0.004 = 7.5
        # 涨跌幅 = (15.0 - 7.5) / 7.5 * 100 = 100%
        assert rates[2].change_pct == pytest.approx(100.0, rel=0.01)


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


# ─── 4b. 趋势标签（人话）测试 ───

class TestFormatTrendLabel:
    """测试 format_trend_label：点位不足、横盘、急涨、缓涨、急跌、缓跌、震荡、英文切换。"""

    def test_insufficient_points(self):
        """有效点位 < 2：返回 '-'. """
        assert format_trend_label([]) == "-"
        assert format_trend_label([5]) == "-"

    def test_invalid_values_filtered(self):
        """<= 0 的无效值被过滤后仍不足 2 个：返回 '-'."""
        assert format_trend_label([0, 0, 0]) == "-"
        assert format_trend_label([-1, 5]) == "-"

    def test_flat(self):
        """全周期振幅不足 1%：横盘。"""
        assert format_trend_label([100, 100, 100]) == "→ 横盘"

    def test_flat_with_tiny_noise(self):
        """振幅 < 1% 的微小波动不被放大为涨跌。"""
        # vmin=99.8, vmax=100.3, spread = 0.5/99.8 ≈ 0.005 < 0.01 → 横盘
        assert format_trend_label([100.0, 100.3, 99.8, 100.1]) == "→ 横盘"

    def test_surge(self):
        """首尾变化 >= 10%：急涨。"""
        assert format_trend_label([100, 110, 120, 115]) == "↑ 急涨"

    def test_gradual_up(self):
        """首尾变化 >= 2% 且 < 10%：缓涨。"""
        assert format_trend_label([100, 101, 102, 103]) == "↗ 缓涨"

    def test_drop(self):
        """首尾变化 <= -10%：急跌。"""
        assert format_trend_label([120, 110, 100, 95]) == "↓ 急跌"

    def test_gradual_down(self):
        """首尾变化 <= -2% 且 > -10%：缓跌。"""
        assert format_trend_label([103, 102, 101, 100]) == "↘ 缓跌"

    def test_choppy(self):
        """振幅 >= 1% 但首尾变化在 ±2% 内：震荡。"""
        # 首 100，末 101，pct = 1% (在 ±2% 内)；spread 较大
        assert format_trend_label([100, 120, 80, 101]) == "↕ 震荡"

    def test_english_flat(self):
        assert format_trend_label([100, 100], english=True) == "- Flat"

    def test_english_surge(self):
        assert format_trend_label([100, 115], english=True) == "^ Surge"

    def test_english_up(self):
        assert format_trend_label([100, 103], english=True) == "/ Up"

    def test_english_drop(self):
        assert format_trend_label([120, 100], english=True) == "v Drop"

    def test_english_down(self):
        assert format_trend_label([103, 100], english=True) == "\\ Down"

    def test_english_choppy(self):
        assert format_trend_label([100, 120, 80, 101], english=True) == "~ Choppy"

    def test_english_insufficient(self):
        assert format_trend_label([], english=True) == "-"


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
        assert len(result.exchange_rates) == 3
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
        assert len(result.exchange_rates) == 3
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
                change_pct=4.42, chaos_value=1.0, exalted_value=13.6,
                sparkline="▃▄▅▆▇█", trend="↗ 缓涨",
            ),
        ]
        result = AnalysisResult(
            latest_ts=LATEST_TS, exchange_rates=rates, change_items=items,
        )
        output = render(result, utf8_ok=True, window_str="24h", min_value=0.01, base="div")
        assert "PoE Ninja" in output
        assert "Exalted" in output
        assert "Chaos" in output
        assert "三角汇率看板" in output
        assert "涨跌幅榜单" in output
        assert "↗ 缓涨" in output
        assert "Div*" in output

    def test_render_ascii_fallback(self):
        """Trend 列使用人话标签，不再渲染 Unicode 方块走势线。"""
        latest = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.003835, "Divine Orb", LATEST_TS),
            "chaos": PriceRecord("chaos", "Chaos Orb", 0.05221, "Divine Orb", LATEST_TS),
        }
        rates = build_exchange_rates(latest, {})
        items = [
            ChangeItem(
                item_key="chaos", item_name="Chaos Orb",
                current_value=0.05221, baseline_value=None,
                change_pct=None, chaos_value=None, exalted_value=None,
                sparkline="▄▄▄▄", trend="→ 横盘",
            ),
        ]
        result = AnalysisResult(
            latest_ts=LATEST_TS, exchange_rates=rates, change_items=items,
        )
        output = render(result, utf8_ok=False, window_str="24h", min_value=0.01, base="div")
        # Trend 列显示人话标签，方块字符不再出现在输出中
        assert "→ 横盘" in output
        assert "▄" not in output


# ─── 9. 端到端 analyze 冒烟测试 ───

class TestAnalyzeEndToEnd:
    def test_full_pipeline(self, db_conn):
        """端到端：标准数据 → analyze → 验证结果。"""
        _seed_standard_data(db_conn)
        result = analyze(db_conn, window_str="24h", tolerance=30, min_value=0, top=15, points=8)
        assert result.latest_ts == LATEST_TS
        assert len(result.exchange_rates) == 3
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

    def test_exalted_value(self, db_conn):
        """折合崇高石计算正确（exalted_value 字段）。"""
        _seed_standard_data(db_conn)
        result = analyze(db_conn, window_str="24h")
        chaos_item = [i for i in result.change_items if i.item_key == "chaos"][0]
        assert chaos_item.exalted_value == pytest.approx(13.6, rel=0.01)



# ─── 10. 中文映射字典加载 ───

class TestLoadZhMap:
    """测试 load_zh_map：主字典生效、人工补丁覆盖、文件缺失降级。"""

    def test_main_dict_loaded(self, tmp_path):
        """主字典正常加载。"""
        import json
        zh_file = tmp_path / "zh_map.json"
        zh_file.write_text(
            json.dumps({"Divine Orb": "神圣石", "Exalted Orb": "崇高石"}),
            encoding="utf-8",
        )
        result = load_zh_map(zh_file, None)
        assert result["Divine Orb"] == "神圣石"
        assert result["Exalted Orb"] == "崇高石"

    def test_override_overrides_main(self, tmp_path):
        """人工补丁覆盖主字典同名键。"""
        import json
        zh_file = tmp_path / "zh_map.json"
        zh_file.write_text(
            json.dumps({"Divine Orb": "神圣石", "Exalted Orb": "崇高石"}),
            encoding="utf-8",
        )
        override_file = tmp_path / "override.json"
        override_file.write_text(
            json.dumps({"Exalted Orb": "崇高神石"}),
            encoding="utf-8",
        )
        result = load_zh_map(zh_file, override_file)
        assert result["Divine Orb"] == "神圣石"
        assert result["Exalted Orb"] == "崇高神石"

    def test_missing_file_returns_empty(self, tmp_path):
        """文件不存在时静默降级为空字典。"""
        result = load_zh_map(tmp_path / "nonexist.json", None)
        assert result == {}

    def test_invalid_json_returns_empty(self, tmp_path):
        """JSON 格式异常时静默降级。"""
        bad_file = tmp_path / "bad.json"
        bad_file.write_text("not valid json {{{", encoding="utf-8")
        result = load_zh_map(bad_file, None)
        assert result == {}

    def test_both_missing(self, tmp_path):
        """两个文件均不存在时返回空字典。"""
        result = load_zh_map(None, None)
        assert result == {}


# ─── 11. 通货名翻译 ───

class TestTranslateName:
    """测试 translate_name：精确匹配、大小写不敏感、英文兜底。"""

    def test_exact_match(self):
        """精确匹配。"""
        zh_map = {"Divine Orb": "神圣石", "Exalted Orb": "崇高石"}
        assert translate_name("Divine Orb", zh_map) == "神圣石"
        assert translate_name("Exalted Orb", zh_map) == "崇高石"

    def test_case_insensitive(self):
        """大小写不敏感匹配。"""
        zh_map = {"Divine Orb": "神圣石"}
        assert translate_name("divine orb", zh_map) == "神圣石"
        assert translate_name("DIVINE ORB", zh_map) == "神圣石"

    def test_fallback_to_english(self):
        """未命中时原样保留英文。"""
        zh_map = {"Divine Orb": "神圣石"}
        assert translate_name("Chaos Orb", zh_map) == "Chaos Orb"

    def test_empty_map(self):
        """空字典时返回英文原名。"""
        assert translate_name("Divine Orb", {}) == "Divine Orb"

    def test_en_mode_forces_english(self):
        """en_mode=True 强制返回英文。"""
        zh_map = {"Divine Orb": "神圣石"}
        assert translate_name("Divine Orb", zh_map, en_mode=True) == "Divine Orb"


# ─── 12. --item 中文模糊搜索 ───

class TestItemFilterChinese:
    """测试 --item 支持中文译名模糊搜索与英文搜索。"""

    def test_chinese_search(self, db_conn):
        """搜索中文译名 '混沌' 命中 chaos。"""
        _seed_standard_data(db_conn)
        zh_map = {"Divine Orb": "神圣石", "Exalted Orb": "崇高石", "Chaos Orb": "混沌石"}
        result = analyze(db_conn, window_str="24h", item_filter="混沌", zh_map=zh_map)
        assert len(result.change_items) == 1
        assert result.change_items[0].item_key == "chaos"

    def test_chinese_search_divine(self, db_conn):
        """搜索 '神圣' 命中 divine（但 divine 不出现在榜单中）。"""
        _seed_standard_data(db_conn)
        zh_map = {"Divine Orb": "神圣石", "Exalted Orb": "崇高石", "Chaos Orb": "混沌石"}
        result = analyze(db_conn, window_str="24h", item_filter="神圣", zh_map=zh_map)
        assert len(result.change_items) == 0

    def test_english_search_still_works(self, db_conn):
        """英文 item_key 搜索仍然正常。"""
        _seed_standard_data(db_conn)
        result = analyze(db_conn, window_str="24h", item_filter="chaos")
        assert len(result.change_items) == 1
        assert result.change_items[0].item_key == "chaos"

    def test_english_name_search(self, db_conn):
        """英文 item_name 搜索命中。"""
        _seed_standard_data(db_conn)
        result = analyze(db_conn, window_str="24h", item_filter="exalted orb", min_value=0)
        assert len(result.change_items) == 1
        assert result.change_items[0].item_key == "exalted"


# ─── 13. --en 开关 ───

class TestEnMode:
    """测试 --en 开关：切回英文展示。"""

    def test_en_mode_shows_english(self, db_conn):
        """en_mode=True 时 ChangeItem.item_name 为英文原名。"""
        _seed_standard_data(db_conn)
        zh_map = {"Divine Orb": "神圣石", "Exalted Orb": "崇高石", "Chaos Orb": "混沌石"}
        result = analyze(db_conn, window_str="24h", zh_map=zh_map, en_mode=True)
        for item in result.change_items:
            assert item.item_name in ("Exalted Orb", "Chaos Orb")

    def test_default_shows_chinese(self, db_conn):
        """默认模式（en_mode=False）显示中文译名。"""
        _seed_standard_data(db_conn)
        zh_map = {"Divine Orb": "神圣石", "Exalted Orb": "崇高石", "Chaos Orb": "混沌石"}
        result = analyze(db_conn, window_str="24h", zh_map=zh_map, en_mode=False, min_value=0)
        names = {item.item_name for item in result.change_items}
        assert "崇高石" in names
        assert "混沌石" in names

    def test_en_mode_exchange_rates(self):
        """en_mode=True 时汇率看板标题用英文。"""
        latest = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.003835, "Divine Orb", LATEST_TS),
            "chaos": PriceRecord("chaos", "Chaos Orb", 0.05221, "Divine Orb", LATEST_TS),
        }
        rates = build_exchange_rates(latest, {}, en_mode=True)
        assert "Divine" in rates[0].label
        assert "Exalted" in rates[0].label

    def test_default_exchange_rates_chinese(self):
        """默认模式汇率看板用中文（需 zh_map）。"""
        latest = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.003835, "Divine Orb", LATEST_TS),
            "chaos": PriceRecord("chaos", "Chaos Orb", 0.05221, "Divine Orb", LATEST_TS),
        }
        zh_map = {"Divine Orb": "神圣石", "Exalted Orb": "崇高石", "Chaos Orb": "混沌石"}
        rates = build_exchange_rates(latest, {}, zh_map=zh_map, en_mode=False)
        assert "神圣石" in rates[0].label
        assert "崇高石" in rates[0].label


# ─── 14. 显示宽度与等宽补齐 ───

class TestDisplayWidth:
    """测试 display_width 与 pad_right / pad_left 等宽对齐。"""

    def test_pure_english(self):
        """纯英文：每字符占 1 格。"""
        assert display_width("Hello") == 5
        assert display_width("Chaos Orb") == 9

    def test_pure_chinese(self):
        """纯中文：每字符占 2 格。"""
        assert display_width("神圣石") == 6
        assert display_width("混沌石") == 6

    def test_mixed(self):
        """中英混排：英文 1 格 + 中文 2 格。"""
        assert display_width("Divine 神圣石") == 13

    def test_pad_right_english(self):
        """左对齐补齐纯英文。"""
        assert pad_right("Hi", 5) == "Hi   "
        assert display_width(pad_right("Hi", 5)) == 5

    def test_pad_right_chinese(self):
        """左对齐补齐纯中文。"""
        assert pad_right("神圣石", 10) == "神圣石    "
        assert display_width(pad_right("神圣石", 10)) == 10

    def test_pad_left_english(self):
        """右对齐补齐纯英文。"""
        assert pad_left("Hi", 5) == "   Hi"
        assert display_width(pad_left("Hi", 5)) == 5

    def test_pad_left_chinese(self):
        """右对齐补齐纯中文。"""
        result = pad_left("混沌石", 10)
        assert display_width(result) == 10
        assert result.endswith("混沌石")

    def test_mixed_alignment(self):
        """中英混排等宽对齐：补齐后显示宽度一致。"""
        en_text = "Chaos Orb"
        zh_text = "混沌石"
        target = max(display_width(en_text), display_width(zh_text)) + 2
        en_padded = pad_right(en_text, target)
        zh_padded = pad_right(zh_text, target)
        assert display_width(en_padded) == display_width(zh_padded) == target


# ─── 15. Price(Div) 自适应小数位 ───

class TestFormatPrice:
    """测试 _format_price 自适应小数位边界。"""

    def test_large_value(self):
        """value >= 10: 保留 2 位小数。"""
        assert _format_price(1221.0) == "1221.00"
        assert _format_price(328.1) == "328.10"

    def test_medium_value(self):
        """0.1 <= value < 10: 保留 4 位小数。"""
        assert _format_price(2.17) == "2.1700"
        assert _format_price(0.2592) == "0.2592"

    def test_small_value(self):
        """value < 0.1: 保留 6 位小数。"""
        assert _format_price(0.003835) == "0.003835"
        assert _format_price(0.05) == "0.050000"

    def test_boundary_10(self):
        """边界值 10：归入 2 位小数。"""
        assert _format_price(10.0) == "10.00"

    def test_boundary_0_1(self):
        """边界值 0.1：归入 4 位小数。"""
        assert _format_price(0.1) == "0.1000"



# ─── 16. 回归测试：--item 不影响汇率看板 ───

class TestItemFilterDoesNotBreakExchange:
    """传 --item 时汇率看板与三轨折算依然正常。"""

    def test_item_filter_keeps_exchange_rates(self, db_conn):
        """--item 混沌 时汇率看板仍显示数值，榜单 Exalted 列仍有折算。"""
        _seed_standard_data(db_conn)
        zh_map = {"Divine Orb": "神圣石", "Exalted Orb": "崇高石", "Chaos Orb": "混沌石"}
        result = analyze(
            db_conn, window_str="24h", min_value=0,
            item_filter="混沌", zh_map=zh_map,
        )
        # 汇率看板正常（不受筛选影响）
        assert len(result.exchange_rates) == 3
        assert "崇高石" in result.exchange_rates[0].label
        assert "N/A" not in result.exchange_rates[0].label
        # 榜单只有 chaos，但三轨列仍有数值
        assert len(result.change_items) == 1
        assert result.change_items[0].item_key == "chaos"
        assert result.change_items[0].chaos_value is not None
        assert result.change_items[0].chaos_value > 0
        assert result.change_items[0].exalted_value is not None
        assert result.change_items[0].exalted_value > 0


# ─── 17. 回归测试：撇号规范化匹配 ───

class TestApostropheNormalization:
    """字典键省略撇号时仍能匹配带撇号的 item_name。"""

    def test_architects_orb(self):
        """字典键 'Architects Orb' 匹配 'Architect's Orb'。"""
        zh_map = {"Architects Orb": "建筑师之球"}
        assert translate_name("Architect's Orb", zh_map) == "建筑师之球"

    def test_hinekoras_lock(self):
        """字典键 'Hinekora's Lock' 匹配 'Hinekora's Lock'（精确）和省略撇号形式。"""
        zh_map = {"Hinekora's Lock": "希纳克拉之锁"}
        # 精确匹配
        assert translate_name("Hinekora's Lock", zh_map) == "希纳克拉之锁"
        # 省略撇号匹配
        zh_map2 = {"Hinekoras Lock": "希纳克拉之锁"}
        assert translate_name("Hinekora's Lock", zh_map2) == "希纳克拉之锁"

    def test_case_insensitive_apostrophe(self):
        """大小写 + 撇号组合匹配。"""
        zh_map = {"architects orb": "建筑师之球"}
        assert translate_name("Architect's Orb", zh_map) == "建筑师之球"


# ─── 18. 三角汇率验证 ───

class TestTriangleExchangeRate:
    """验证 1 Chaos = ? Exalted 交叉汇率及其历史涨跌幅。"""

    def test_triangle_rate_value(self, db_conn):
        """1 Chaos = chaos_val / exalted_val Exalted。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS)
        _insert(db_conn, "divine", "Divine Orb", 1.0, BASELINE_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, LATEST_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, BASELINE_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.06, LATEST_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.03, BASELINE_TS)
        result = analyze(db_conn, window_str="24h", min_value=0)
        assert len(result.exchange_rates) == 3
        # 第三条汇率：1 Chaos = 0.06 / 0.004 = 15.0 Exalted
        assert result.exchange_rates[2].rate == pytest.approx(15.0, rel=0.01)
        # 历史汇率：0.03 / 0.004 = 7.5；涨跌幅 = (15.0 - 7.5) / 7.5 * 100 = 100%
        assert result.exchange_rates[2].change_pct == pytest.approx(100.0, rel=0.01)

    def test_triangle_rate_missing_data(self, db_conn):
        """缺失 chaos 或 exalted 时第三条汇率降级为 N/A。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS)
        _insert(db_conn, "divine", "Divine Orb", 1.0, BASELINE_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, LATEST_TS)
        result = analyze(db_conn, window_str="24h", min_value=0)
        assert len(result.exchange_rates) == 3
        assert "N/A" in result.exchange_rates[2].label
        assert result.exchange_rates[2].change_pct is None


# ─── 19. 多基准涨跌幅防约分验证（关键用例）───

class TestMultiBaseChangePct:
    """验证 --base 切换时涨跌幅按各自基准独立计算。"""

    def test_div_vs_chaos_base(self, db_conn):
        """神圣石相对混沌石暴涨 100%，通货 A 的混沌石价格实际不变。

        场景：
          - 最新：divine=1.0, chaos=0.05, A_div=0.1 → A in chaos = 0.1/0.05 = 2.0
          - 历史：divine=1.0, chaos=0.1, A_div=0.2 → A in chaos = 0.2/0.1 = 2.0
          → divine 相对 chaos: (1/0.05 - 1/0.1) / (1/0.1) = (20-10)/10 = +100%
          → A in div: (0.1-0.2)/0.2 = -50%
          → A in chaos: (2.0-2.0)/2.0 = 0%
        """
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS)
        _insert(db_conn, "divine", "Divine Orb", 1.0, BASELINE_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, LATEST_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.1, BASELINE_TS)
        _insert(db_conn, "item-a", "Item A", 0.1, LATEST_TS)
        _insert(db_conn, "item-a", "Item A", 0.2, BASELINE_TS)

        # --base div：A 的 Div 价从 0.2 降到 0.1，涨跌幅 -50%
        result_div = analyze(db_conn, window_str="24h", min_value=0, base="div")
        a_div = [i for i in result_div.change_items if i.item_key == "item-a"][0]
        assert a_div.change_pct == pytest.approx(-50.0, rel=0.01)

        # --base chaos：A 的 Chaos 价不变（2.0 vs 2.0），涨跌幅 0%
        result_chaos = analyze(db_conn, window_str="24h", min_value=0, base="chaos")
        a_chaos = [i for i in result_chaos.change_items if i.item_key == "item-a"][0]
        assert a_chaos.change_pct == pytest.approx(0.0, rel=0.01)

        # --base chaos 时 divine 出现在榜单中（不再排除 divine）
        divine_in_chaos = [i for i in result_chaos.change_items if i.item_key == "divine"]
        assert len(divine_in_chaos) == 1
        # divine 相对 chaos：最新 1/0.05=20，历史 1/0.1=10，涨跌幅 +100%
        assert divine_in_chaos[0].change_pct == pytest.approx(100.0, rel=0.01)

        # --base chaos 时 chaos 被排除
        chaos_in_chaos = [i for i in result_chaos.change_items if i.item_key == "chaos"]
        assert len(chaos_in_chaos) == 0


# ─── 20. 多基准走势线验证 ───

class TestMultiBaseSparkline:
    """同一组数据在 --base div 与 --base chaos 下生成的 Sparkline 反映各自基准的真实趋势。"""

    def test_sparkline_differs_by_base(self, db_conn):
        """构造价格序列使 div 基准和 chaos 基准的走势线形态不同。"""
        ts_list = [
            "2026-12-18T14:33:03Z",
            "2026-12-18T12:00:00Z",
            "2026-12-18T10:00:00Z",
            "2026-12-18T08:00:00Z",
            "2026-12-18T06:00:00Z",
        ]
        chaos_values = [0.05, 0.06, 0.08, 0.06, 0.05]
        item_a_values = [0.1, 0.1, 0.1, 0.1, 0.1]

        for ts, cv, av in zip(ts_list, chaos_values, item_a_values):
            _insert(db_conn, "divine", "Divine Orb", 1.0, ts)
            _insert(db_conn, "chaos", "Chaos Orb", cv, ts)
            _insert(db_conn, "item-a", "Item A", av, ts)

        # --base div：A 的 Div 价恒定 → 横盘走势线
        result_div = analyze(db_conn, window_str="24h", min_value=0, base="div", points=5)
        a_div = [i for i in result_div.change_items if i.item_key == "item-a"][0]
        assert a_div.sparkline == "▄▄▄▄▄"

        # --base chaos：A 的 Chaos 价 = A_div / chaos，chaos 先涨后跌 → A 的 Chaos 价先跌后涨
        result_chaos = analyze(db_conn, window_str="24h", min_value=0, base="chaos", points=5)
        a_chaos = [i for i in result_chaos.change_items if i.item_key == "item-a"][0]
        assert a_chaos.sparkline != "▄▄▄▄▄"
        assert a_chaos.sparkline[0] in "█▇▆▅▄"
        assert a_chaos.sparkline[-1] in "█▇▆▅▄"


# ─── 21. 默认底价与显式 --min-value 验证 ───

class TestDefaultMinValue:
    """不同 --base 自动应用不同默认底价，且显式传 --min-value 时生效。"""

    def test_default_min_value_by_base(self, db_conn):
        """--base div 默认 0.01，--base chaos 默认 1.0。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS)
        _insert(db_conn, "divine", "Divine Orb", 1.0, BASELINE_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, LATEST_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, BASELINE_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, LATEST_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, BASELINE_TS)
        _insert(db_conn, "item-b", "Item B", 0.005, LATEST_TS)
        _insert(db_conn, "item-b", "Item B", 0.005, BASELINE_TS)

        # --base div, min_value=None → 默认 0.01；item-b Div 价 0.005 < 0.01 → 被过滤
        result_div = analyze(db_conn, window_str="24h", min_value=None, base="div")
        b_div = [i for i in result_div.change_items if i.item_key == "item-b"]
        assert len(b_div) == 0

        # --base chaos, min_value=None → 默认 1.0；item-b Chaos 价 = 0.005/0.05 = 0.1 < 1.0 → 被过滤
        result_chaos = analyze(db_conn, window_str="24h", min_value=None, base="chaos")
        b_chaos = [i for i in result_chaos.change_items if i.item_key == "item-b"]
        assert len(b_chaos) == 0

    def test_explicit_min_value_overrides_default(self, db_conn):
        """显式传 --min-value=0 时不过滤。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS)
        _insert(db_conn, "divine", "Divine Orb", 1.0, BASELINE_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, LATEST_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, BASELINE_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, LATEST_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, BASELINE_TS)
        _insert(db_conn, "item-c", "Item C", 0.001, LATEST_TS)
        _insert(db_conn, "item-c", "Item C", 0.001, BASELINE_TS)

        result = analyze(db_conn, window_str="24h", min_value=0, base="div")
        c_items = [i for i in result.change_items if i.item_key == "item-c"]
        assert len(c_items) == 1


# ─── 22. 不变量保护验证 ───

class TestInvariantProtection:
    """--base chaos --item 筛选时，顶部三角汇率及三轨报价不受过滤影响。"""

    def test_item_filter_does_not_break_triangle_rates(self, db_conn):
        """--item 筛选不影响三角汇率看板与三轨报价。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS)
        _insert(db_conn, "divine", "Divine Orb", 1.0, BASELINE_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, LATEST_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, BASELINE_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, LATEST_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, BASELINE_TS)
        _insert(db_conn, "item-a", "Item A", 0.1, LATEST_TS)
        _insert(db_conn, "item-a", "Item A", 0.1, BASELINE_TS)

        zh_map = {"Divine Orb": "神圣石", "Exalted Orb": "崇高石", "Chaos Orb": "混沌石"}

        result = analyze(
            db_conn, window_str="24h", min_value=0, base="chaos",
            item_filter="item-a", zh_map=zh_map,
        )

        assert len(result.exchange_rates) == 3
        for rate in result.exchange_rates:
            assert "N/A" not in rate.label

        assert len(result.change_items) == 1
        item = result.change_items[0]
        assert item.chaos_value is not None
        assert item.chaos_value > 0
        assert item.exalted_value is not None
        assert item.exalted_value > 0


# ─── 23. 异常兜底：最新快照缺失基准通货 ───

class TestBaseMissingFallback:
    """最新快照缺失基准通货时优雅提示不报错。"""

    def test_missing_chaos_base_graceful(self, db_conn):
        """--base chaos 但最新快照无 chaos 记录 → 优雅返回空榜单。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS)
        _insert(db_conn, "divine", "Divine Orb", 1.0, BASELINE_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, LATEST_TS)
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, BASELINE_TS)

        result = analyze(db_conn, window_str="24h", min_value=0, base="chaos")
        assert len(result.exchange_rates) == 3
        assert result.change_items == []

    def test_missing_exalted_base_graceful(self, db_conn):
        """--base ex 但最新快照无 exalted 记录 → 优雅返回空榜单。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS)
        _insert(db_conn, "divine", "Divine Orb", 1.0, BASELINE_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, LATEST_TS)
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, BASELINE_TS)

        result = analyze(db_conn, window_str="24h", min_value=0, base="ex")
        assert len(result.exchange_rates) == 3
        assert result.change_items == []


# ─── 24. 多分类支持：--list-categories ───


class TestListCategories:
    """测试 fetch_all_categories 与 fetch_category_snapshot_count。"""

    def test_fetch_all_categories(self, db_conn):
        """获取所有已采集分类名。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS, category="Currency")
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, LATEST_TS, category="Currency")
        _insert(db_conn, "shaper", "Shaper's Blade", 25.0, LATEST_TS, category="UniqueWeapons")
        categories = fetch_all_categories(db_conn)
        assert "Currency" in categories
        assert "UniqueWeapons" in categories

    def test_fetch_category_snapshot_count(self, db_conn):
        """获取指定分类最新快照的不重复物品数量。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS, category="Currency")
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, LATEST_TS, category="Currency")
        _insert(db_conn, "shaper", "Shaper's Blade", 25.0, LATEST_TS, category="UniqueWeapons")
        count = fetch_category_snapshot_count(db_conn, "poe_ninja", "Currency")
        assert count == 2
        count_stash = fetch_category_snapshot_count(db_conn, "poe_ninja", "UniqueWeapons")
        assert count_stash == 1


# ─── 25. 多分类支持：--category UniqueWeapons 自动借用 Currency 汇率 ───


class TestCategoryUniqueWeapons:
    """测试 --category UniqueWeapons 时三角汇率仍从 Currency 提取。"""

    def test_unique_weapons_borrows_currency_rates(self, db_conn):
        """查询 UniqueWeapons 时，汇率看板仍从 Currency 数据计算。"""
        # Currency 数据（用于汇率）
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS, category="Currency")
        _insert(db_conn, "divine", "Divine Orb", 1.0, BASELINE_TS, category="Currency")
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, LATEST_TS, category="Currency")
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, BASELINE_TS, category="Currency")
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, LATEST_TS, category="Currency")
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, BASELINE_TS, category="Currency")
        # UniqueWeapons 数据
        _insert(db_conn, "runeseekers-call-runic-fork", "Runeseeker's Call", 12.5,
                LATEST_TS, category="UniqueWeapons",
                extra={"base_type": "Runic Fork", "source_type": "stash"})
        _insert(db_conn, "runeseekers-call-runic-fork", "Runeseeker's Call", 10.0,
                BASELINE_TS, category="UniqueWeapons",
                extra={"base_type": "Runic Fork", "source_type": "stash"})

        result = analyze(db_conn, category="UniqueWeapons", window_str="24h", min_value=0)
        # 汇率看板正常（来自 Currency）
        assert len(result.exchange_rates) == 3
        assert "N/A" not in result.exchange_rates[0].label
        # 榜单包含 UniqueWeapons 物品
        assert len(result.change_items) == 1
        assert result.change_items[0].item_key == "runeseekers-call-runic-fork"
        # 三轨价格使用 Currency 汇率折算
        assert result.change_items[0].chaos_value is not None
        assert result.change_items[0].exalted_value is not None

    def test_category_case_insensitive(self, db_conn):
        """分类名大小写不敏感匹配。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS, category="Currency")
        _insert(db_conn, "shaper", "Shaper's Blade", 25.0, LATEST_TS, category="UniqueWeapons")
        # 传小写 uniqueweapons 应匹配 UniqueWeapons
        result = analyze(db_conn, category="uniqueweapons", window_str="24h", min_value=0)
        assert len(result.change_items) == 1
        assert result.change_items[0].item_key == "shaper"


# ─── 26. 多分类支持：--category all 跨类查询 ───


class TestCategoryAll:
    """测试 --category all 跨全部分类合并查询。"""

    def test_all_merges_categories(self, db_conn):
        """--category all 合并 Currency 与 UniqueWeapons 的数据。"""
        # Currency
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS, category="Currency")
        _insert(db_conn, "divine", "Divine Orb", 1.0, BASELINE_TS, category="Currency")
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, LATEST_TS, category="Currency")
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, BASELINE_TS, category="Currency")
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, LATEST_TS, category="Currency")
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, BASELINE_TS, category="Currency")
        # UniqueWeapons
        _insert(db_conn, "runeseekers-call-runic-fork", "Runeseeker's Call", 12.5,
                LATEST_TS, category="UniqueWeapons",
                extra={"base_type": "Runic Fork", "source_type": "stash"})
        _insert(db_conn, "runeseekers-call-undying-promise", "Runeseeker's Call", 8.3,
                LATEST_TS, category="UniqueWeapons",
                extra={"base_type": "Undying Promise", "source_type": "stash"})

        result = analyze(db_conn, category="all", window_str="24h", min_value=0)
        # 汇率看板仍来自 Currency
        assert len(result.exchange_rates) == 3
        # 榜单包含 Currency 的 chaos/exalted + UniqueWeapons 的传奇
        item_keys = {i.item_key for i in result.change_items}
        assert "chaos" in item_keys
        assert "exalted" in item_keys
        assert "runeseekers-call-runic-fork" in item_keys
        assert "runeseekers-call-undying-promise" in item_keys
        # --category all 时名称后标注所属分类
        for item in result.change_items:
            if item.item_key.startswith("runeseekers"):
                assert "[UniqueWeapons]" in item.item_name


# ─── 27. 同名传奇不同底材自动追加 base_type ───


class TestBaseTypeSuffix:
    """测试同名不同底材传奇装备自动追加 base_type 区分。"""

    def test_duplicate_name_appends_base_type(self, db_conn):
        """两条同名 Runeseeker's Call 不同底材 → 名称后追加 (base_type)。"""
        # Currency（汇率）
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS, category="Currency")
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, LATEST_TS, category="Currency")
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, LATEST_TS, category="Currency")
        # UniqueWeapons：两条同名不同底材
        _insert(db_conn, "runeseekers-call-runic-fork", "Runeseeker's Call", 12.5,
                LATEST_TS, category="UniqueWeapons",
                extra={"base_type": "Runic Fork", "source_type": "stash"})
        _insert(db_conn, "runeseekers-call-undying-promise", "Runeseeker's Call", 8.3,
                LATEST_TS, category="UniqueWeapons",
                extra={"base_type": "Undying Promise", "source_type": "stash"})

        result = analyze(db_conn, category="UniqueWeapons", window_str="24h", min_value=0)
        runeseekers = [i for i in result.change_items if "Runeseeker" in i.item_name]
        assert len(runeseekers) == 2
        # 两条都有 base_type 后缀
        names = {i.item_name for i in runeseekers}
        assert "Runeseeker's Call (Runic Fork)" in names
        assert "Runeseeker's Call (Undying Promise)" in names

    def test_no_suffix_when_no_duplicate(self, db_conn):
        """无同名冲突时不追加 base_type。"""
        _insert(db_conn, "divine", "Divine Orb", 1.0, LATEST_TS, category="Currency")
        _insert(db_conn, "exalted", "Exalted Orb", 0.004, LATEST_TS, category="Currency")
        _insert(db_conn, "chaos", "Chaos Orb", 0.05, LATEST_TS, category="Currency")
        _insert(db_conn, "shaper-elysian-blade", "Shaper's Blade", 25.0,
                LATEST_TS, category="UniqueWeapons",
                extra={"base_type": "Elysian Blade", "source_type": "stash"})

        result = analyze(db_conn, category="UniqueWeapons", window_str="24h", min_value=0)
        shaper = [i for i in result.change_items if "Shaper" in i.item_name]
        assert len(shaper) == 1
        # 无同名冲突，不追加 base_type
        assert shaper[0].item_name == "Shaper's Blade"


# ─── 28. render 标题栏显示分类 ───


class TestRenderCategory:
    """测试 render 标题栏显示当前查询的分类名。"""

    def test_render_shows_category(self):
        """render 输出包含分类名称。"""
        latest = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.003835, "Divine Orb", LATEST_TS),
            "chaos": PriceRecord("chaos", "Chaos Orb", 0.05221, "Divine Orb", LATEST_TS),
        }
        rates = build_exchange_rates(latest, {})
        result = AnalysisResult(
            latest_ts=LATEST_TS, exchange_rates=rates, change_items=[],
        )
        output = render(result, utf8_ok=True, category="UniqueWeapons")
        assert "分类: UniqueWeapons" in output

    def test_render_shows_all(self):
        """render --category all 时标题栏显示 all。"""
        latest = {
            "exalted": PriceRecord("exalted", "Exalted Orb", 0.003835, "Divine Orb", LATEST_TS),
            "chaos": PriceRecord("chaos", "Chaos Orb", 0.05221, "Divine Orb", LATEST_TS),
        }
        rates = build_exchange_rates(latest, {})
        result = AnalysisResult(
            latest_ts=LATEST_TS, exchange_rates=rates, change_items=[],
        )
        output = render(result, utf8_ok=True, category="all")
        assert "分类: all" in output

