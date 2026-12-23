"""The README keeps its promises: its samples run as printed, and its links lead somewhere."""

import re
import subprocess
import sys
from pathlib import Path

import pytest
from fakes import cells, read_only_batch

import redshift_mcp_skeleton.redshift as redshift
from redshift_mcp_skeleton.redshift import DataApi, Settings

ROOT = Path(__file__).parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
SAMPLES = re.findall(r"^```python\n(.*?)^```", README, re.S | re.M)
FILES = {m.group(1): code for code in SAMPLES if (m := re.match(r"# (\w+\.py)\n", code))}


def test_the_first_tool_runs_as_printed_through_a_real_client(tmp_path):
    for name, code in FILES.items():
        (tmp_path / name).write_text(code, encoding="utf-8")
    done = subprocess.run([sys.executable, "try_it.py"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    good, bad_year, bad_region = re.split(r"^(?=\{'region')", done.stdout, flags=re.M)[1:]
    assert " ok\n" in good and "2026-02" in good and '"truncated"' in good
    # The category is what a client looks for; the MCP SDK puts its own words in front.
    line = "Error executing tool monthly_orders: invalid_input: no data for 1999, only 2026 is available"
    assert " failed\n" + line in bad_year
    assert line in README
    assert " failed\n" in bad_region and "invalid_input" not in bad_region
    assert done.stderr.count('"tool": "monthly_orders"') == 2  # the audit records; none for bad arguments


def test_the_redshift_version_of_the_first_tool_binds_its_values(monkeypatch):
    client = read_only_batch([("order_month", "varchar"), ("order_cnt", "int8")], [cells("2026-01", 120)])
    monkeypatch.setattr(redshift, "default_api", lambda: DataApi(Settings(workgroup="wg", database="db"), client=client))
    names = {}
    exec(FILES["sales.py"], names)
    exec(next(code for code in SAMPLES if "mart.orders_monthly" in code), names)
    assert names["monthly_orders"]("North", 2026).rows == [["2026-01", 120]]
    assert client.batch_parameters() == [{"region": "North", "order_year": "2026"}]


@pytest.mark.parametrize("page", ["README.md", "examples/sql/README.md", "examples/agents/README.md"])
def test_links_and_anchors_lead_somewhere(page):
    text = (ROOT / page).read_text(encoding="utf-8")
    anchors = {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in re.findall(r"^#+ (.+)$", text, re.M)}
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if target.startswith("#"):
            assert target[1:] in anchors, target
        elif "://" not in target:
            assert ((ROOT / page).parent / target).exists(), target
