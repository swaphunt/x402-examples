"""Tests for the swaphunt-mcp server against a local fake API (tests/fake_swaphunt.py). No real money.

The server runs as a subprocess over stdio, the way an MCP client runs it. The fake answers with
the prices, payTo and parameters of tests/fixtures/endpoints_402.json, a snapshot of the live 402
responses (refresh with scripts/snapshot_402.py), so the contract tests compare every tool with what
the real API declares.

    pip install -r tests/requirements.txt
    python -m pytest tests -q
"""
import json
import os
import re
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

import anyio
import pytest
from eth_account import Account

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_swaphunt  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "mcp-server"
VERSION = re.search(r'__version__ = "([^"]+)"', (PKG / "src/swaphunt_mcp/__init__.py").read_text())[1]
FIXTURE = json.loads((ROOT / "tests/fixtures/endpoints_402.json").read_text())
ENDPOINTS = {e["path"]: e for e in FIXTURE["endpoints"]}
PAY_TO = FIXTURE["endpoints"][0]["pay_to"]
OTHER_PAY_TO = "0x000000000000000000000000000000000000dEaD"


def usd(path: str, factor: int = 1) -> float:
    """The fixture's (= live 402's) price for a route, times the fake's price factor."""
    return int(ENDPOINTS[path]["amount"]) * factor / 1e6


# Prices used below come from the fixture, so a price change needs only scripts/snapshot_402.py.
FG, FUND, REGIME = usd("/v1/market/fear-greed"), usd("/v1/derivatives/funding-rates"), usd("/v1/regime/current")
HALVING, SESSION = usd("/v1/market/halving"), usd("/v1/context/session")
FREE_TOOLS = {"get_spending", "pm_fees"}  # local, never call the API
REQUIRED_ARGS = {"is_this_a_breakout": {"level": 1.0}, "is_this_support": {"level": 1.0}}
ENV_KEYS = ("FAKE_PRICE_FACTOR", "FAKE_LIST_FACTOR", "FAKE_LIST_STATUS", "FAKE_PAY_TO", "FAKE_SWITCH_PAY_TO",
            "FAKE_STATUS", "X402_PAY", "PRIVATE_KEY",
            "PRIVATE_KEY_FILE", "MAX_SPEND_USD", "PAYTO_ALLOWLIST", "SWAPHUNT_API_URL", "BASE_RPC_URL",
            "X402_PENDING_FILE")
# Requests to anything but the local fake go to a dead proxy: the tests never reach the live API or Base.
OFFLINE = {"HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "NO_PROXY": "127.0.0.1"}


@pytest.fixture()
def api(monkeypatch, tmp_path):
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    fake_swaphunt.reset()
    server = fake_swaphunt.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setenv("SWAPHUNT_API_URL", url)
    monkeypatch.setenv("BASE_RPC_URL", url + "/rpc")
    monkeypatch.setenv("X402_PENDING_FILE", str(tmp_path / "pending.json"))
    yield url
    server.shutdown()


@pytest.fixture()
def key():
    return Account.create().key.hex()  # throwaway; the fake never settles anything


def server_env(extra: dict | None = None) -> dict:
    return {**os.environ, "PYTHONPATH": str(PKG / "src"), **OFFLINE, **(extra or {})}


async def _session(env: dict, calls: list[tuple[str, dict]]):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, args=["-m", "swaphunt_mcp"], env=server_env(env))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as s:
            init = await s.initialize()
            tools = (await s.list_tools()).tools
            results = []
            for name, args in calls:
                res = await s.call_tool(name, args)
                results.append(json.loads(res.content[0].text))
            return init, tools, results


def mcp_run(env: dict, calls: list[tuple[str, dict]]):
    return anyio.run(_session, env, calls)


def run_cli(*args, env=None):
    return subprocess.run([sys.executable, "-m", "swaphunt_mcp", *args], capture_output=True, text=True,
                          timeout=120, env=server_env(env))


def advertised(description: str) -> float:
    return float(re.search(r"Costs \$([0-9.]+) USDC per call\.$", description)[1])


def signed_requests() -> list[dict]:
    return [r for r in fake_swaphunt.requests_log if r["signed"]]


# --- Contract: every tool against the API's own 402 -------------------------

def test_every_tool_matches_the_api_contract(api):
    _, tools, _ = mcp_run({}, [])
    paid = [t for t in tools if t.name not in FREE_TOOLS]
    assert {t.name for t in tools} >= FREE_TOOLS and len(paid) == len(ENDPOINTS)
    _, _, results = mcp_run({}, [(t.name, REQUIRED_ARGS.get(t.name, {})) for t in paid])
    log = fake_swaphunt.requests_log
    assert len(log) == len(paid), "each dry run sends exactly one unpaid request"
    seen = {}
    for tool, result, req in zip(paid, results, log):
        e = ENDPOINTS.get(req["path"])
        assert e is not None, f"{tool.name} calls {req['path']}, which the API does not sell"
        assert req["path"] not in seen, f"{tool.name} and {seen.get(req['path'])} call the same route"
        seen[req["path"]] = tool.name
        price = int(e["amount"]) / 1e6
        assert advertised(tool.description) == pytest.approx(price), f"{tool.name}: price in description"
        assert result["dry_run"] is True and result["would_cost_usd"] == pytest.approx(price), tool.name
        api_params = e["params"]
        props = tool.input_schema.get("properties", {})
        assert set(props) <= set(api_params), f"{tool.name}: parameters the API does not declare"
        assert set(req["query"]) <= set(api_params), f"{tool.name}: sent parameters the API does not declare"
        required = {n for n, p in api_params.items() if p["required"]}
        assert required <= set(tool.input_schema.get("required", [])), f"{tool.name}: API-required params"
        for name, spec in props.items():
            if "default" in spec and "default" in api_params[name]:
                assert spec["default"] == api_params[name]["default"], f"{tool.name}.{name} default"
    assert set(seen) == set(ENDPOINTS), f"routes without a tool: {sorted(set(ENDPOINTS) - set(seen))}"


def test_built_in_prices_are_the_snapshot_of_the_live_402s():
    # prices.json (descriptions + fallback limit) and the fixture are written together by
    # scripts/snapshot_402.py; tests/test_live_prices.py compares both with the live API.
    prices = json.loads((PKG / "src/swaphunt_mcp/prices.json").read_text())["usd"]
    assert prices == {p: usd(p) for p in ENDPOINTS}


def test_docs_show_the_built_in_prices():
    # The MCP README's tool table and docs/endpoints.md must show the same prices as prices.json.
    prices = json.loads((PKG / "src/swaphunt_mcp/prices.json").read_text())["usd"]
    src = (PKG / "src/swaphunt_mcp/server.py").read_text()
    tool_path = {m[2]: m[1] for m in re.finditer(r'@paid\("([^"]+)",.*?\nasync def (\w+)', src, re.S)}
    assert set(tool_path.values()) == set(prices)
    readme = dict(re.findall(r"\| `(\w+)` \| \$([0-9.]+) \|", (PKG / "README.md").read_text()))
    assert {t: float(readme.get(t, "nan")) for t in tool_path} == {t: prices[p] for t, p in tool_path.items()}
    endpoints = (ROOT / "docs/endpoints.md").read_text()
    for path, usd in prices.items():
        assert f"| `{path}` | ${usd:.3f} |" in endpoints and f"#### `{path}` — ${usd:.3f}" in endpoints, path


def test_tool_descriptions_say_when_to_use_and_use_one_name_per_argument(api):
    _, tools, _ = mcp_run({}, [])
    for t in tools:
        body = t.description.split(" Costs $")[0].removeprefix("Free, runs locally (no API call, no payment). ")
        assert body.startswith(("Use when the user asks", "Use when the user wants")), t.name
        assert " Returns" in body and " Ex: " in body and len(body) <= 300, (t.name, len(body))
        old = set(t.input_schema.get("properties", {})) & {"asset", "assets", "coin", "lookback", "quote", "currency"}
        assert not old, (t.name, old)


def test_instructions_say_which_tools_are_free_and_that_dry_run_pays_nothing(api):
    init, _, _ = mcp_run({}, [])
    text = init.instructions
    assert "Every tool except get_spending" not in text
    assert "pm_fees and get_spending are free" in text
    assert "X402_PAY=1" in text and "dry run" in text and "pays nothing" in text


def test_every_parameter_has_a_description(api):
    _, tools, _ = mcp_run({}, [])
    for t in tools:
        for name, spec in t.input_schema.get("properties", {}).items():
            assert len(spec.get("description", "").strip()) >= 10, f"{t.name}.{name} has no description"


def test_descriptions_do_not_mislead_the_agent(api):
    _, tools, _ = mcp_run({}, [])
    desc = {t.name: t.description for t in tools}
    pm = next(t for t in tools if t.name == "pm_fees")
    assert "contracts is the number of contracts; if the user gives a USD amount, contracts = USD / price" in desc["pm_fees"]
    assert "not dollars" in pm.input_schema["properties"]["contracts"]["description"]
    assert desc["get_market_regime"].startswith("Use when the user asks whether BTC (Bitcoin only")
    assert "does not assess resistance" in desc["is_this_support"]
    assert "stops" not in desc["get_expected_move"] and "not a forecast" in desc["get_expected_move"]
    # Prices come from prices.json and change; a sentence comparing them goes stale (0.9.1 said get_prices
    # costs less than get_price, which stopped being true when SwapHunt's price test ended).
    for name, d in desc.items():
        assert not re.search(r"cheaper|costs less|more expensive|costs more", d, re.I), name
    assert "use get_prices" in desc["get_price"]


def test_tools_and_server_identify_themselves(api):
    init, tools, (spending,) = mcp_run({}, [("get_spending", {})])
    assert init.server_info.name == "swaphunt" and init.server_info.version == VERSION
    assert len(tools) == len(ENDPOINTS) + len(FREE_TOOLS)
    assert spending == {"payments_enabled": False, "spent_usd": 0.0, "paid_calls": 0, "cap_usd": 0.1,
                        "remaining_usd": 0.1}


# --- Dry run ------------------------------------------------------------------

def test_dry_run_pays_nothing_and_sends_user_agent(api, key):
    # A key is configured but X402_PAY is not set: still a dry run.
    _, _, (dry, spending) = mcp_run({"PRIVATE_KEY": key}, [("get_fear_greed", {}), ("get_spending", {})])
    assert dry["dry_run"] is True and dry["would_cost_usd"] == FG
    assert dry["network"] == "eip155:8453" and dry["pay_to"] == PAY_TO
    assert signed_requests() == [] and fake_swaphunt.paid_log == []
    assert spending["spent_usd"] == 0 and spending["paid_calls"] == 0
    assert {r["user_agent"] for r in fake_swaphunt.requests_log} == {f"swaphunt-mcp/{VERSION}"}


def test_not_covered_is_free(api, key):
    _, _, (res, spending) = mcp_run({"X402_PAY": "1", "PRIVATE_KEY": key},
                                    [("is_this_a_dip", {"symbol": "notcovered"}), ("get_spending", {})])
    assert res["error"] == "not_covered" and res["charged"] is False and res["covered"] == ["BTC", "ETH", "SOL"]
    assert signed_requests() == [] and spending["spent_usd"] == 0


# --- Paying and the session cap -----------------------------------------------

def test_pays_and_caps_the_session(api, key):
    calls = [("get_fear_greed", {}), ("get_market_regime", {}), ("get_halving", {}),
             ("get_trading_session", {}), ("get_spending", {})]
    cap = round(FG + REGIME + HALVING, 6)  # exactly the first three; the session call does not fit
    _, _, (fg, regime, halving, capped, spending) = mcp_run(
        {"X402_PAY": "1", "PRIVATE_KEY": key, "MAX_SPEND_USD": f"{cap:g}"}, calls)
    assert fg["cost_usd"] == FG and fg["tx"].startswith("https://basescan.org/tx/0x")
    assert fg["data"]["path"] == "/v1/market/fear-greed"
    assert regime["cost_usd"] == REGIME and halving["session_spent_usd"] == pytest.approx(cap)
    assert halving["session_remaining_usd"] == pytest.approx(0)
    assert "Session spending cap reached" in capped["error"]
    assert spending["paid_calls"] == 3 and spending["spent_usd"] == pytest.approx(cap)
    assert [p["path"] for p in fake_swaphunt.paid_log] == [
        "/v1/market/fear-greed", "/v1/regime/current", "/v1/market/halving"]
    assert all(p["to"].lower() == PAY_TO.lower() for p in fake_swaphunt.paid_log)
    # The capped call got its quote but was never signed.
    assert len(signed_requests()) == 3
    assert {r["user_agent"] for r in fake_swaphunt.requests_log} == {f"swaphunt-mcp/{VERSION}"}


def test_cap_of_zero_pays_nothing(api, key):
    _, _, (res,) = mcp_run({"X402_PAY": "1", "PRIVATE_KEY": key, "MAX_SPEND_USD": "0"}, [("get_fear_greed", {})])
    # A single call above the whole cap is refused before the session budget is even consulted.
    assert res["error"].startswith(f"Refused: /v1/market/fear-greed costs ${FG:.3f}, more than MAX_SPEND_USD=$0.")
    assert signed_requests() == []


def test_refuses_price_above_advertised(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_PRICE_FACTOR", "2")  # read by the fake API in this process
    _, _, (res, dry) = mcp_run({"X402_PAY": "1", "PRIVATE_KEY": key, "MAX_SPEND_USD": "1"},
                               [("get_funding_rates", {}), ("get_spending", {})])
    assert res["error"].startswith(f"Refused: /v1/derivatives/funding-rates now costs ${2 * FUND:.3f}, more than the "
                                   f"${FUND:.3f} listed in this release of swaphunt-mcp ({VERSION}). "
                                   "Update swaphunt-mcp to pay the new price.")
    assert signed_requests() == [] and dry["spent_usd"] == 0
    _, _, (res,) = mcp_run({}, [("get_funding_rates", {})])  # a dry run reports the refusal too
    assert res["error"].startswith("Refused:")


def test_payment_locked_to_the_quote(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_SWITCH_PAY_TO", OTHER_PAY_TO)  # the paid retry quotes another payTo
    _, _, (res, spending) = mcp_run({"X402_PAY": "1", "PRIVATE_KEY": key},
                                    [("get_fear_greed", {}), ("get_spending", {})])
    assert res["error"].startswith("Not paid: the payment terms changed")
    assert signed_requests() == [] and fake_swaphunt.paid_log == [] and spending["spent_usd"] == 0


def test_failed_paid_call_counts_as_possibly_paid(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_STATUS", "503")
    _, _, (res, spending) = mcp_run({"X402_PAY": "1", "PRIVATE_KEY": key},
                                    [("get_fear_greed", {}), ("get_spending", {})])
    assert res["error"].startswith(f"Possibly paid ${FG:.3f}") and spending["spent_usd"] == FG


# --- Advertised prices from /.well-known/x402 --------------------------------

def test_price_change_in_the_price_list_needs_a_release(api, key, monkeypatch):
    # The API doubles a price and lists it in /.well-known/x402: the built-in price (the one in the tool's
    # description) is a hard limit, so this release refuses before signing and says what to do.
    monkeypatch.setenv("FAKE_PRICE_FACTOR", "2")
    monkeypatch.setenv("FAKE_LIST_FACTOR", "2")
    _, tools, (res, session, spending) = mcp_run(
        {"X402_PAY": "1", "PRIVATE_KEY": key, "MAX_SPEND_USD": "1"},
        [("get_funding_rates", {}), ("get_trading_session", {}), ("get_spending", {})])
    described = advertised(next(t for t in tools if t.name == "get_funding_rates").description)
    assert described == FUND
    assert res["error"] == (f"Refused: /v1/derivatives/funding-rates now costs ${2 * FUND:.3f}, more than the "
                            f"${FUND:.3f} listed in this release of swaphunt-mcp ({VERSION}). Update swaphunt-mcp "
                            "to pay the new price. Nothing was signed or paid.")
    assert session["error"].startswith(f"Refused: /v1/context/session now costs ${2 * SESSION:.3f}")
    assert signed_requests() == [] and fake_swaphunt.paid_log == [] and spending["spent_usd"] == 0
    _, _, (dry,) = mcp_run({}, [("get_funding_rates", {})])  # a dry run shows the refusal as well
    assert "Update swaphunt-mcp" in dry["error"]


def test_lower_live_price_is_paid(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_PRICE_FACTOR", "0.5")
    monkeypatch.setenv("FAKE_LIST_FACTOR", "0.5")
    _, _, (res,) = mcp_run({"X402_PAY": "1", "PRIVATE_KEY": key}, [("get_funding_rates", {})])
    assert res["cost_usd"] == pytest.approx(FUND / 2)
    half = int(ENDPOINTS["/v1/derivatives/funding-rates"]["amount"]) // 2
    assert [p["amount"] for p in fake_swaphunt.paid_log] == [str(half)]


def test_refuses_a_402_above_the_price_list(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_LIST_FACTOR", "0.5")  # the list lowers the price; the 402 still asks the built-in one
    _, _, (res, spending) = mcp_run({"X402_PAY": "1", "PRIVATE_KEY": key, "MAX_SPEND_USD": "1"},
                                    [("get_funding_rates", {}), ("get_spending", {})])
    assert res["error"].startswith(f"Refused: /v1/derivatives/funding-rates now costs ${FUND:.3f}, more than the "
                                   f"advertised ${FUND / 2:.3f} (the API's price list)")
    assert signed_requests() == [] and spending["spent_usd"] == 0


def test_price_list_unavailable_falls_back_to_built_in_prices(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_LIST_STATUS", "503")
    _, _, (ok,) = mcp_run({"X402_PAY": "1", "PRIVATE_KEY": key}, [("get_fear_greed", {})])
    assert ok["cost_usd"] == FG  # the built-in price allows the live 402
    monkeypatch.setenv("FAKE_PRICE_FACTOR", "2")
    monkeypatch.setenv("FAKE_LIST_FACTOR", "2")  # ignored: the list cannot be fetched
    _, _, (res,) = mcp_run({"X402_PAY": "1", "PRIVATE_KEY": key, "MAX_SPEND_USD": "1"}, [("get_fear_greed", {})])
    assert res["error"].startswith(f"Refused: /v1/market/fear-greed now costs ${2 * FG:.3f}, more than the "
                                   f"${FG:.3f} listed in this release of swaphunt-mcp")
    assert len(fake_swaphunt.paid_log) == 1


def test_price_list_is_fetched_once_per_hour_not_per_call(api, key):
    _, _, results = mcp_run({"X402_PAY": "1", "PRIVATE_KEY": key},
                            [("get_fear_greed", {}), ("get_market_regime", {}), ("get_halving", {})])
    assert all("cost_usd" in r for r in results) and fake_swaphunt.price_list_fetches == 1


def test_refuses_a_price_above_max_spend(api, key, monkeypatch):
    cap = round(FUND / 2, 6)  # the advertised price, but more than the user's cap
    _, _, (res,) = mcp_run({"MAX_SPEND_USD": f"{cap:g}"}, [("get_funding_rates", {})])
    assert res["error"].startswith(f"Refused: /v1/derivatives/funding-rates costs ${FUND:.3f}, more than "
                                   f"MAX_SPEND_USD=${cap:g}")
    assert signed_requests() == []


@pytest.mark.parametrize("cap", ["nan", "NaN", "inf", "-inf", "-0.5", "lots"])
def test_max_spend_must_be_a_finite_amount(api, cap):
    r = run_cli("--version", env={"MAX_SPEND_USD": cap})
    assert r.returncode == 1 and f"MAX_SPEND_USD={cap!r}" in r.stderr, r.stderr


# --- PAYTO_ALLOWLIST ----------------------------------------------------------

def test_payto_allowlist_refuses_before_signing(api, key):
    env = {"X402_PAY": "1", "PRIVATE_KEY": key, "PAYTO_ALLOWLIST": OTHER_PAY_TO}
    _, _, (res, spending) = mcp_run(env, [("get_fear_greed", {}), ("get_spending", {})])
    assert res["error"].startswith(f"Refused: /v1/market/fear-greed asks for payment to {PAY_TO}")
    assert "not in PAYTO_ALLOWLIST" in res["error"]
    assert signed_requests() == [] and fake_swaphunt.paid_log == [] and spending["spent_usd"] == 0
    _, _, (dry,) = mcp_run({"PAYTO_ALLOWLIST": OTHER_PAY_TO}, [("get_fear_greed", {})])
    assert dry["error"].startswith("Refused:"), "a dry run shows the refusal as well"


def test_payto_allowlist_allows_listed_address(api, key):
    # Case does not matter, and several addresses may be listed.
    env = {"X402_PAY": "1", "PRIVATE_KEY": key, "PAYTO_ALLOWLIST": f"{OTHER_PAY_TO}, {PAY_TO.upper().replace('0X', '0x')}"}
    _, _, (res,) = mcp_run(env, [("get_fear_greed", {})])
    assert res["cost_usd"] == FG and len(fake_swaphunt.paid_log) == 1


def test_payto_allowlist_rejects_bad_entries(api):
    r = run_cli("--version", env={"PAYTO_ALLOWLIST": "0x1234,not-an-address"})
    assert r.returncode == 1 and "PAYTO_ALLOWLIST has an entry that is not an address: '0x1234'" in r.stderr


# --- Command line -------------------------------------------------------------

def test_version(api):
    r = run_cli("--version")
    assert r.returncode == 0 and r.stdout.strip() == f"swaphunt-mcp {VERSION}"


def test_check_compares_prices_and_pays_nothing(api, monkeypatch):
    r = run_cli("--check")
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"{len(ENDPOINTS)} paid tools, 0 mismatches" in r.stdout
    assert signed_requests() == []
    monkeypatch.setenv("FAKE_PRICE_FACTOR", "2")
    r = run_cli("--check")
    assert r.returncode == 1 and f"{len(ENDPOINTS)} mismatches" in r.stdout


def test_pay_without_key_refuses_to_start(api):
    r = run_cli(env={"X402_PAY": "1"})
    assert r.returncode == 1 and "needs PRIVATE_KEY or PRIVATE_KEY_FILE" in r.stderr


def _key_file(tmp_path, key: str, mode: int):
    f = tmp_path / "wallet.key"
    f.write_text(key + "\n")
    f.chmod(mode)
    return f


def test_private_key_file_pays_and_never_enters_the_environment(api, key, tmp_path):
    f = _key_file(tmp_path, key, 0o600)
    _, _, (res,) = mcp_run({"X402_PAY": "1", "PRIVATE_KEY_FILE": str(f)}, [("get_fear_greed", {})])
    assert res["cost_usd"] == FG and len(fake_swaphunt.paid_log) == 1
    probe = "import os, swaphunt_mcp.server as s; print('PRIVATE_KEY' in os.environ, s._private_key is None)"
    for pay in ("", "1"):  # not read at import, and never copied into os.environ
        r = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=60,
                           env=server_env({"X402_PAY": pay, "PRIVATE_KEY_FILE": str(f)}))
        assert r.stdout.split() == ["False", "True"], r.stdout + r.stderr


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX")
def test_private_key_file_readable_by_others_is_refused(api, key, tmp_path):
    f = _key_file(tmp_path, key, 0o644)
    r = run_cli(env={"X402_PAY": "1", "PRIVATE_KEY_FILE": str(f)})
    assert r.returncode == 1 and f"chmod 600 {f}" in r.stderr and key not in r.stderr
    _, _, (dry,) = mcp_run({"PRIVATE_KEY_FILE": str(f)}, [("get_fear_greed", {})])
    assert dry["dry_run"] is True, "a dry run never reads the key file"
    assert signed_requests() == []


def test_private_key_and_key_file_together_are_refused(api, key, tmp_path):
    f = _key_file(tmp_path, key, 0o600)
    r = run_cli(env={"X402_PAY": "1", "PRIVATE_KEY": key, "PRIVATE_KEY_FILE": str(f)})
    assert r.returncode == 1 and "not both" in r.stderr


# --- Package metadata ---------------------------------------------------------

def test_versions_and_settings_agree():
    sj = json.loads((PKG / "server.json").read_text())
    pyproject = tomllib.loads((PKG / "pyproject.toml").read_text())
    assert sj["version"] == VERSION
    (pkg,) = sj["packages"]
    assert pkg["version"] == VERSION and pkg["identifier"] == pyproject["project"]["name"] == "swaphunt-mcp"
    assert 1 <= len(sj["description"]) <= 100  # registry schema limit
    env_names = {e["name"] for e in pkg["environmentVariables"]}
    assert env_names == {"X402_PAY", "PRIVATE_KEY_FILE", "PRIVATE_KEY", "MAX_SPEND_USD", "PAYTO_ALLOWLIST",
                         "X402_PENDING_FILE", "BASE_RPC_URL"}
    assert f"## {VERSION} " in (PKG / "CHANGELOG.md").read_text()
    readme = (PKG / "README.md").read_text()
    for name in env_names:
        assert f"`{name}`" in readme, f"README does not document {name}"


# --- pm_fees: free, local (pmfees) --------------------------------------------
# Expected values are the worked examples in pmfees' README (github.com/swaphunt/pmfees).

PM_README_EXAMPLES = [
    ({"platform": "kalshi", "price": 0.33, "contracts": 7}, 0.1084),  # 2.31 + 0.108339 -> 2.4184
    ({"platform": "kalshi", "price": 0.50, "contracts": 1}, 0.0175),  # centicent rounding, not $0.02
    ({"platform": "kalshi", "price": 0.50, "contracts": 100}, 1.75),
    ({"platform": "kalshi", "price": 0.25, "contracts": 100, "multiplier": 0.5}, 0.6563),
    ({"platform": "kalshi", "price": 0.50, "contracts": 100, "side": "maker"}, 0.0),  # maker M defaults to 0
    ({"platform": "kalshi", "price": 0.50, "contracts": 100, "side": "maker", "multiplier": 1}, 0.4375),
    ({"platform": "polymarket-us", "price": 0.10, "contracts": 1000, "tier": "4"}, 6.26),
    # polymarket.com changes rates at 2026-11-20 23:59 UTC (Crypto 0.07 -> 0.01), so the fill time is pinned
    ({"platform": "polymarket", "price": 0.25, "contracts": 100, "category": "Crypto", "at": "2026-11-20T12:00Z"}, 1.3125),
    ({"platform": "polymarket", "price": 0.25, "contracts": 100, "category": "Crypto", "at": "2026-11-20T23:59Z"}, 0.1875),
    ({"platform": "polymarket", "price": 0.50, "contracts": 100, "category": "Tech", "at": "2026-11-20T23:58Z"}, 1.0),
    ({"platform": "polymarket", "price": 0.50, "contracts": 100, "category": "Tech", "at": "2026-11-21T00:00Z"}, 1.25),
]


def test_pm_fees_matches_pmfees_readme_examples(api):
    _, tools, results = mcp_run({}, [("pm_fees", args) for args, _ in PM_README_EXAMPLES] + [("get_spending", {})])
    for (args, want), res in zip(PM_README_EXAMPLES, results):
        assert "error" not in res, (args, res)
        assert res["fee_usd"] == pytest.approx(want), (args, res["fee_usd"])
    k = results[0]
    assert k["platform"] == "kalshi" and k["side"] == "taker" and k["direction"] == "buy"
    assert k["fee_schedule_version"] == "7.7.26" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", k["as_of"])
    assert results[2]["fee_pct_of_trade_value"] == pytest.approx(3.5)
    assert results[6]["fee_schedule_version"] is None and results[6]["as_of"]
    assert fake_swaphunt.requests_log == [], "pm_fees must not call the API"
    assert results[-1]["spent_usd"] == 0 and results[-1]["paid_calls"] == 0
    tool = next(t for t in tools if t.name == "pm_fees")
    a = tool.annotations
    assert a.read_only_hint is True and a.destructive_hint is False and a.open_world_hint is False
    assert "Free" in tool.description and "Costs $" not in tool.description
    assert set(tool.input_schema["required"]) == {"platform", "price", "contracts"}


def test_pm_fees_break_even_matches_pmfees_readme(api):
    _, _, (res,) = mcp_run({}, [("pm_fees", {"platform": "polymarket-us", "price": 0.40, "contracts": 500,
                                             "tier": "2"})])
    assert res["break_even"]["exit_price"] == pytest.approx(0.45) and res["break_even"]["move_cents"] == pytest.approx(5)
    assert res["break_even"]["exit_direction"] == "sell"


def test_pm_fees_rejects_invalid_orders_with_pmfees_messages(api):
    calls = [
        ("pm_fees", {"platform": "kalshi", "price": 0.5, "contracts": 1.555}),
        ("pm_fees", {"platform": "polymarket-us", "price": 0.5, "contracts": 1.255}),
        ("pm_fees", {"platform": "polymarket", "price": 0.5, "contracts": 10}),
        ("pm_fees", {"platform": "kalshi", "price": 1.2, "contracts": 1}),
        ("pm_fees", {"platform": "polymarket-us", "price": 0.5, "contracts": 1, "tier": "9"}),
    ]
    _, _, results = mcp_run({}, calls)
    msgs = [r["message"] for r in results]
    assert all(r["error"] == "invalid_input" for r in results), results
    assert "multiple of 0.01 on kalshi" in msgs[0]
    assert "multiple of 0.01 on polymarket-us" in msgs[1]
    assert "needs a category" in msgs[2] and "Crypto" in msgs[2]
    assert "price must be between 0 and 1" in msgs[3]
    assert "unknown Polymarket US tier 9" in msgs[4]
    assert fake_swaphunt.requests_log == []
