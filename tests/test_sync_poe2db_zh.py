"""tools/sync_poe2db_zh.py 的离线单元测试。

严禁联网，仅使用内联极简 HTML 片段覆盖解析逻辑与 CLI 端到端流程。
"""

import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

# 项目根目录锚定，确保 tools 包可导入
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.sync_poe2db_zh import parse_currency_html, parse_poe2db_html


# ---------------------------------------------------------------------------
# 测试用例 1：正常提取带 data-hover 和 img 的 <a> 标签
# ---------------------------------------------------------------------------

def test_normal_extraction():
    """正常提取带 data-hover 和 img 的 <a> 标签。"""
    html = """<html><body>
<a data-hover="https://cdn.poe2db.tw/cache2/cn/Poe_Data_BaseItemTypes_hover/xxx"
   href="Divine_Orb"><img src="icon.png" height="16" />神圣石</a>
</body></html>"""
    result = parse_currency_html(html)
    assert "Divine Orb" in result
    assert result["Divine Orb"] == "神圣石"


# ---------------------------------------------------------------------------
# 测试用例 2：跳过纯图标链接、外部链接和导航链接
# ---------------------------------------------------------------------------

def test_skip_icon_only_and_external():
    """自动跳过仅有图标无文字的 <a> 标签，以及外部链接/导航链接。"""
    html = """<html><body>
<a data-hover="https://cdn.poe2db.tw/cache2/cn/Poe_Data_BaseItemTypes_hover/xxx"
   href="Divine_Orb"><img src="icon.png" height="16" /></a>
<a data-hover="https://cdn.poe2db.tw/cache2/cn/Poe_Data_BaseItemTypes_hover/xxx"
   href="https://example.com">External Link</a>
<a data-hover="https://cdn.poe2db.tw/cache2/cn/Poe_Data_BaseItemTypes_hover/xxx"
   href="/nav/path">Navigation</a>
</body></html>"""
    result = parse_currency_html(html)
    assert len(result) == 0


# ---------------------------------------------------------------------------
# 测试用例 3：URL 编码与多下划线处理
# ---------------------------------------------------------------------------

def test_url_decoding_and_multi_underscore():
    """正确处理带 URL 编码与多下划线的 href。"""
    html = """<html><body>
<a data-hover="https://cdn.poe2db.tw/cache2/cn/Poe_Data_BaseItemTypes_hover/xxx"
   href="Orb_of_Annulment"><img src="icon.png" height="16" />剔除石</a>
<a data-hover="https://cdn.poe2db.tw/cache2/cn/Poe_Data_BaseItemTypes_hover/xxx"
   href="Hinekora%27s_Lock"><img src="icon.png" height="16" />希内科拉之锁</a>
</body></html>"""
    result = parse_currency_html(html)
    assert "Orb of Annulment" in result
    assert result["Orb of Annulment"] == "剔除石"
    assert "Hinekora's Lock" in result
    assert result["Hinekora's Lock"] == "希内科拉之锁"


# ---------------------------------------------------------------------------
# 测试用例 4：CLI --from-file + --output 端到端测试
# ---------------------------------------------------------------------------

def test_cli_from_file(tmp_path):
    """CLI --from-file + --output 端到端测试，验证生成的 UTF-8 JSON 格式正确。"""
    html_content = """<html><body>
<a data-hover="https://cdn.poe2db.tw/cache2/cn/Poe_Data_BaseItemTypes_hover/xxx"
   href="Divine_Orb"><img src="icon.png" height="16" />神圣石</a>
<a data-hover="https://cdn.poe2db.tw/cache2/cn/Poe_Data_BaseItemTypes_hover/xxx"
   href="Chaos_Orb"><img src="icon.png" height="16" />混沌石</a>
</body></html>"""
    html_file = tmp_path / "test.html"
    html_file.write_text(html_content, encoding="utf-8")

    output_file = tmp_path / "output.json"
    script_path = PROJECT_ROOT / "tools" / "sync_poe2db_zh.py"

    import os

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"

    result = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--from-file",
            str(html_file),
            "--output",
            str(output_file),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )

    assert result.returncode == 0, f"CLI 执行失败: {result.stderr}"
    assert output_file.exists()

    # 验证生成的 JSON 格式正确且内容无误
    data = json.loads(output_file.read_text(encoding="utf-8"))
    assert "Divine Orb" in data
    assert data["Divine Orb"] == "神圣石"
    assert "Chaos Orb" in data
    assert data["Chaos Orb"] == "混沌石"

    # 验证 JSON 键按字母序排列
    keys = list(data.keys())
    assert keys == sorted(keys)


# ---------------------------------------------------------------------------
# 测试用例 5：传奇装备页解析（/cn/ 前缀 + uniqueName 优先）
# ---------------------------------------------------------------------------

def test_unique_item_parsing():
    """传奇页：剥离 /cn/ 前缀，仅取 uniqueName（不含底材名）。"""
    html = """<html><body>
<a class="UniqueItem" data-hover="https://cdn.poe2db.tw/cache2/cn/xxx"
   href="/cn/Runeseekers_Call">
   <span class="uniqueName">符文猎手的呼唤</span>
   <span class="uniqueTypeLine">符文之叉</span>
</a>
</body></html>"""
    result = parse_currency_html(html)
    assert "Runeseekers Call" in result
    assert result["Runeseekers Call"] == "符文猎手的呼唤"
    # 底材名不应作为任何值出现
    assert "符文之叉" not in result.values()


# ---------------------------------------------------------------------------
# 测试用例 6：普通 /cn/ 前缀词条与外部/导航链接区分
# ---------------------------------------------------------------------------

def test_cn_prefix_and_external_links():
    """带 /cn/ 前缀的词条被接受，外部链接与导航链接（含 /）被拒绝。"""
    html = """<html><body>
<a data-hover="https://cdn.poe2db.tw/cache2/cn/xxx" href="/cn/Divine_Orb">神圣石</a>
<a data-hover="https://cdn.poe2db.tw/cache2/cn/xxx" href="/cn/Items/Sub">导航</a>
<a data-hover="https://cdn.poe2db.tw/cache2/cn/xxx" href="https://example.com">外部</a>
</body></html>"""
    result = parse_currency_html(html)
    assert "Divine Orb" in result
    assert result["Divine Orb"] == "神圣石"
    # 导航链接（剥离 /cn/ 后仍含 /）与外部链接均被拒绝
    assert "Items Sub" not in result
    assert "导航" not in result.values()
    assert "外部" not in result.values()


# ---------------------------------------------------------------------------
# 测试用例 7：多文件 --from-file 重复传参合并（setdefault 先到先得）
# ---------------------------------------------------------------------------

def test_multi_file_merge_setdefault(tmp_path):
    """重复 --from-file 合并时，先到先得：首个文件的同名键不被覆盖。"""
    html1 = '<a data-hover="x" href="Divine_Orb">神圣石</a>'
    html2 = (
        '<a data-hover="x" href="Divine_Orb">神圣石官方</a>'
        '<a data-hover="x" href="Chaos_Orb">混沌石</a>'
    )
    f1 = tmp_path / "a.html"
    f1.write_text(html1, encoding="utf-8")
    f2 = tmp_path / "b.html"
    f2.write_text(html2, encoding="utf-8")

    output_file = tmp_path / "output.json"
    script_path = PROJECT_ROOT / "tools" / "sync_poe2db_zh.py"

    import os

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"

    result = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--from-file",
            str(f1),
            "--from-file",
            str(f2),
            "--output",
            str(output_file),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )

    assert result.returncode == 0, f"CLI 执行失败: {result.stderr}"
    data = json.loads(output_file.read_text(encoding="utf-8"))
    # 先到先得：第一个文件的"神圣石"优先
    assert data["Divine Orb"] == "神圣石"
    assert data["Chaos Orb"] == "混沌石"


# ---------------------------------------------------------------------------
# 测试用例 8：批量联网单页容错（mock 3 页，1 页 404，其余成功且页间 sleep）
# ---------------------------------------------------------------------------

def test_batch_fetch_single_page_fault_tolerance(tmp_path, monkeypatch):
    """3 页中 1 页返回 404，其余 2 页成功合并写入 JSON，且页间调用 sleep。"""
    import tools.sync_poe2db_zh as mod
    import time as time_mod

    sleep_calls: list[float] = []
    monkeypatch.setattr(time_mod, "sleep", lambda s: sleep_calls.append(s))

    pages = {
        "https://poe2db.tw/cn/Stackable_Currency": (
            '<a data-hover="x" href="Divine_Orb">神圣石</a>'
        ),
        "https://poe2db.tw/cn/Unique_item": (
            '<a class="UniqueItem" data-hover="x" href="/cn/Runeseekers_Call">'
            '<span class="uniqueName">符文猎手的呼唤</span>'
            '<span class="uniqueTypeLine">符文之叉</span></a>'
        ),
        "https://poe2db.tw/cn/Essence": (
            '<a data-hover="x" href="Essence_of_Rage">暴怒精华</a>'
        ),
    }

    class FakeResponse:
        def __init__(self, text: str, status: int = 200) -> None:
            self.text = text
            self.status_code = status

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError(
                    f"{self.status_code} Error",
                    request=httpx.Request("GET", "https://poe2db.tw"),
                    response=self,
                )

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def get(self, url):
            if url == "https://poe2db.tw/cn/Essence":
                return FakeResponse("", status=404)
            return FakeResponse(pages[url])

        def close(self) -> None:
            pass

    monkeypatch.setattr(httpx, "Client", FakeClient)

    output_file = tmp_path / "output.json"
    argv = [
        "sync_poe2db_zh.py",
        "--url", "https://poe2db.tw/cn/Stackable_Currency",
        "--url", "https://poe2db.tw/cn/Unique_item",
        "--url", "https://poe2db.tw/cn/Essence",
        "--delay", "0",
        "--output", str(output_file),
    ]
    monkeypatch.setattr(sys, "argv", argv)

    mod.main()  # 不应抛异常

    assert output_file.exists()
    data = json.loads(output_file.read_text(encoding="utf-8"))
    assert "Divine Orb" in data
    assert data["Divine Orb"] == "神圣石"
    assert "Runeseekers Call" in data
    assert data["Runeseekers Call"] == "符文猎手的呼唤"
    # 3 页中第 3 页失败，其余 2 页成功；页间应调用 sleep 两次
    assert len(sleep_calls) == 2


# ---------------------------------------------------------------------------
# 测试用例 9：全页失败返回非零退出码且不破坏已有旧字典文件
# ---------------------------------------------------------------------------

def test_all_pages_fail_preserves_existing(tmp_path, monkeypatch):
    """所有页面均失败时返回非零退出码，且不覆盖已有旧字典文件。"""
    import tools.sync_poe2db_zh as mod

    output_file = tmp_path / "output.json"
    output_file.write_text(
        json.dumps({"Old Key": "旧值"}, ensure_ascii=False), encoding="utf-8"
    )

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def get(self, url):
            raise httpx.ConnectError("network down")

        def close(self) -> None:
            pass

    monkeypatch.setattr(httpx, "Client", FakeClient)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "sync_poe2db_zh.py",
            "--url", "https://poe2db.tw/cn/Stackable_Currency",
            "--output", str(output_file),
        ],
    )

    with pytest.raises(SystemExit) as exc_info:
        mod.main()
    assert exc_info.value.code != 0

    # 旧字典文件内容未被破坏
    data = json.loads(output_file.read_text(encoding="utf-8"))
    assert data == {"Old Key": "旧值"}

