"""The READMEs state the tool count and price range from the code, not by hand.

Paid tools and their prices come from mcp-server/src/swaphunt_mcp/prices.json (the hard per-call
limit); free tools are the ones registered with @mcp.tool instead of @paid.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "mcp-server" / "src" / "swaphunt_mcp"
PRICES = json.loads((PKG / "prices.json").read_text())["usd"]
SERVER = (PKG / "server.py").read_text()

PAID = len(re.findall(r"^@paid\(", SERVER, re.M))
FREE = len(re.findall(r"^@mcp\.tool\(", SERVER, re.M))
RANGE = f"${min(PRICES.values()):.3f}-{max(PRICES.values()):.3f}"


def test_every_paid_tool_has_a_built_in_price():
    assert PAID == len(PRICES)


def test_root_readme_counts_and_price_range():
    text = (ROOT / "README.md").read_text()
    assert f"{PAID + FREE} tools: {PAID} SwapHunt market tools at {RANGE} per call" in text
    assert f"{PAID + FREE} tools for Claude and other AI agents: {PAID} paid" in text
    assert f"{RANGE} per paid tool call" in text


def test_mcp_readme_counts():
    text = (ROOT / "mcp-server" / "README.md").read_text()
    assert f"gives Claude and other AI agents {PAID} paid SwapHunt tools" in text
    assert f"For all {PAID + FREE} tools ({PAID} paid, {FREE} free)" in text


def test_no_tool_price_above_the_built_in_maximum():
    top = max(PRICES.values())
    for name in ("README.md", "mcp-server/README.md"):
        rows = [ln for ln in (ROOT / name).read_text().splitlines() if ln.startswith("| `get_")]
        for row in rows:
            for p in re.findall(r"\$(\d+\.\d+)", row):
                assert float(p) <= top, (name, row)
