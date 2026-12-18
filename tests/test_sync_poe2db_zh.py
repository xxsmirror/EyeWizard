"""tools/sync_poe2db_zh.py 的离线单元测试。

严禁联网，仅使用内联极简 HTML 片段覆盖解析逻辑与 CLI 端到端流程。
"""

import json
import subprocess
import sys
from pathlib import Path

# 项目根目录锚定，确保 tools 包可导入
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.sync_poe2db_zh import parse_currency_html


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
