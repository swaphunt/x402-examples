"""Every paid tool's description price against the live SwapHunt API. Pays nothing.

Runs only with SWAPHUNT_LIVE=1 (CI job `live-prices`, also on a weekly schedule), because it needs
the network. It starts the server over stdio against https://x402.swaphunt.dev, reads every tool
description, dry-runs every paid tool (one unpaid request each, which the API answers with a 402)
and fetches /.well-known/x402. It fails when a description shows another price than the live 402
or the live price list. Fix: `python3 scripts/snapshot_402.py`, commit, release.

    SWAPHUNT_LIVE=1 python -m pytest tests/test_live_prices.py -q
"""
import json
import os
import urllib.request

import pytest

from test_mcp_server import ENDPOINTS, FREE_TOOLS, REQUIRED_ARGS, advertised, mcp_run

LIVE = "https://x402.swaphunt.dev"
USDC_ON_BASE = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"
NO_PROXY_ENV = {"HTTPS_PROXY": "", "HTTP_PROXY": "", "NO_PROXY": "", "SWAPHUNT_API_URL": LIVE}

pytestmark = pytest.mark.skipif(os.getenv("SWAPHUNT_LIVE") != "1", reason="needs the network: SWAPHUNT_LIVE=1")


def live_price_list() -> dict[str, float]:
    req = urllib.request.Request(LIVE + "/.well-known/x402", headers={"User-Agent": "swaphunt-mcp-tests"})
    with urllib.request.urlopen(req, timeout=30) as r:
        doc = json.load(r)
    out = {}
    for res in doc["resources"]:
        for acc in res.get("accepts", []):
            if acc.get("network") == "eip155:8453" and acc.get("asset", "").lower() == USDC_ON_BASE:
                out[res["url"].removeprefix(LIVE)] = int(acc["amount"]) / 1e6
    return out


def test_descriptions_match_the_live_prices(tmp_path):
    _, tools, _ = mcp_run({**NO_PROXY_ENV, "X402_PENDING_FILE": str(tmp_path / "p.json")}, [])
    paid = [t for t in tools if t.name not in FREE_TOOLS]
    assert len(paid) == len(ENDPOINTS)
    _, _, dry = mcp_run({**NO_PROXY_ENV, "X402_PENDING_FILE": str(tmp_path / "p.json")},
                        [(t.name, REQUIRED_ARGS.get(t.name, {})) for t in paid])
    listed = live_price_list()
    wrong = []
    for tool, res in zip(paid, dry):
        desc = advertised(tool.description)
        if not res.get("dry_run"):
            wrong.append(f"{tool.name}: no live quote ({res.get('error')})")
            continue
        live = res["would_cost_usd"]
        if abs(desc - live) > 1e-9:
            wrong.append(f"{tool.name}: description ${desc:.3f}, live 402 ${live:.3f}")
        elif not any(abs(desc - p) < 1e-9 for p in listed.values()) or live not in listed.values():
            wrong.append(f"{tool.name}: ${live:.3f} is not in the live price list")
    assert not wrong, "run scripts/snapshot_402.py and release:\n" + "\n".join(wrong)
