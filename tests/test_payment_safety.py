"""Payment safety of every example against the local fake API (tests/fake_swaphunt.py). No real money:
the fake settles nothing on a chain, and its /rpc stands in for Base when payments are reconciled.

What must hold for the quickstart (Python and TypeScript), alert-bot, daily-brief and the MCP server:
- Never pay more than the advertised price of the endpoint that is called.
- Pay only an address on the fixed payTo allowlist (SwapHunt's own); an empty allowlist pays no one.
- Only exact USDC on Base, and only paymentFlow "authorization" (never "upfront", which settles first).
- A payment with an unknown outcome (timeout, lost response, crash) blocks every new payment until it
  is reconciled, and a retry of the same call never pays twice.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest
from eth_account import Account

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_swaphunt  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
GUARD_COPIES = [ROOT / "quickstart/python/x402_guard.py", ROOT / "alert-bot/x402_guard.py",
                ROOT / "daily-brief/x402_guard.py", ROOT / "mcp-server/src/swaphunt_mcp/x402_guard.py"]
FIXTURE = json.loads((ROOT / "tests/fixtures/endpoints_402.json").read_text())
PAY_TO = FIXTURE["endpoints"][0]["pay_to"]
OTHER_PAY_TO = "0x000000000000000000000000000000000000dEaD"
# Live prices (USDC atomic units) from the fixture, so a price change needs only scripts/snapshot_402.py.
AMOUNT = {e["path"]: e["amount"] for e in FIXTURE["endpoints"]}
FG_AMOUNT, PRICE_AMOUNT = AMOUNT["/v1/market/fear-greed"], AMOUNT["/v1/tools/price"]
FG_USD, PRICE_USD = f"${int(FG_AMOUNT) / 1e6:.3f}", f"${int(PRICE_AMOUNT) / 1e6:.3f}"
TS_DIR = ROOT / "quickstart/typescript"
HAVE_TS = shutil.which("node") is not None and (TS_DIR / "node_modules/@x402/fetch").is_dir()
FAKE_KEYS = [k for k in os.environ if k.startswith("FAKE_")] + [
    "X402_PAY", "PRIVATE_KEY", "PRIVATE_KEY_FILE", "MAX_SPEND_USD", "PAYTO_ALLOWLIST", "SWAPHUNT_API_URL",
    "BASE_RPC_URL", "X402_PENDING_FILE"]


@pytest.fixture()
def api(monkeypatch, tmp_path):
    for k in FAKE_KEYS:
        monkeypatch.delenv(k, raising=False)
    fake_swaphunt.reset()
    server = fake_swaphunt.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setenv("SWAPHUNT_API_URL", url)
    monkeypatch.setenv("BASE_RPC_URL", url + "/rpc")
    monkeypatch.setenv("X402_PENDING_FILE", str(tmp_path / "pending.json"))
    yield SimpleNamespace(url=url, pending=tmp_path / "pending.json", tmp=tmp_path)
    server.shutdown()


@pytest.fixture()
def key():
    return Account.create().key.hex()  # throwaway; the fake never settles anything on a chain


def signed():
    return [r for r in fake_swaphunt.requests_log if r["signed"]]


def expire_pending(path: Path) -> None:
    """Pretend the pending authorizations' validBefore has passed (instead of waiting minutes)."""
    state = json.loads(path.read_text())
    for e in state["entries"]:
        if e.get("nonce"):
            e["valid_before"] = int(time.time()) - 120
    path.write_text(json.dumps(state))


# Every request that is not to the local fake goes to a dead proxy, so a script that ignored
# SWAPHUNT_API_URL or BASE_RPC_URL fails instead of reaching the live API or Base.
OFFLINE = {"HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "NO_PROXY": "127.0.0.1",
           "NODE_USE_ENV_PROXY": "1"}


def run(cmd: list[str], cwd: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONUNBUFFERED": "1", **OFFLINE, **(env or {})})


# --- The guard module ---------------------------------------------------------

def test_guard_copies_are_identical():
    # Each example folder can be copied on its own, so each carries the same guard file.
    texts = {p.read_text() for p in GUARD_COPIES}
    assert len(texts) == 1, "the x402_guard.py copies differ; copy mcp-server/src/swaphunt_mcp/x402_guard.py"


def _guard():
    sys.path.insert(0, str(ROOT / "mcp-server/src"))
    from swaphunt_mcp import x402_guard
    return x402_guard


def _req(**kw):
    from x402.schemas import PaymentRequirements
    base = dict(scheme="exact", network="eip155:8453", asset="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                amount="5000", pay_to=PAY_TO, max_timeout_seconds=60, extra={"name": "USD Coin", "version": "2"})
    return PaymentRequirements(**{**base, **kw})


def test_allowlist_is_swaphunts_own_address():
    g = _guard()
    assert g.PAY_TO_ALLOWLIST == frozenset({PAY_TO.lower()}) and g.SWAPHUNT_PAY_TO == PAY_TO


@pytest.mark.parametrize("req, allowlist, reason", [
    (dict(pay_to=OTHER_PAY_TO), None, "not in the allowlist"),
    (dict(), frozenset(), "allowlist is empty"),
    (dict(amount="5001"), None, "more than the advertised"),
    (dict(network="eip155:137"), None, "only exact USDC on Base"),
    (dict(asset="0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"), None, "only exact USDC on Base"),
    (dict(extra={"name": "USD Coin", "version": "2", "paymentFlow": "upfront"}), None, "upfront"),
    (dict(extra={"name": "USD Coin", "version": "2", "paymentFlow": "escrow"}), None, "escrow"),
])
def test_policy_refuses(req, allowlist, reason):
    g = _guard()
    r = _req(**req)
    why = g.refusal(r, 5000) if allowlist is None else g.refusal(r, 5000, allowlist)
    assert why is not None and reason in why
    policy = g.payment_policy(5000) if allowlist is None else g.payment_policy(5000, allowlist=allowlist)
    assert policy(2, [r]) == []


def test_policy_accepts_the_advertised_terms_and_never_v1():
    g = _guard()
    ok = [_req(), _req(amount="4000", pay_to=PAY_TO.lower()),
          _req(extra={"name": "USD Coin", "version": "2", "paymentFlow": "authorization"})]
    assert all(g.refusal(r, 5000) is None for r in ok)
    assert g.payment_policy(5000)(2, ok) == ok
    assert g.payment_policy(5000)(1, ok) == [], "x402 v1 requirements are never paid"
    quote = _req()
    assert g.payment_policy(5000, quote)(2, [_req(amount="4000"), quote]) == [quote], "locked to the quote"


def test_authorization_state_selector():
    from eth_utils import keccak
    assert _guard().AUTHORIZATION_STATE == "0x" + keccak(text="authorizationState(address,bytes32)")[:4].hex()


# --- Quickstart (Python and TypeScript) ---------------------------------------

LANGS = ["python", pytest.param("typescript", marks=pytest.mark.skipif(
    not HAVE_TS, reason="needs node and `npm ci` in quickstart/typescript"))]


def quickstart(lang: str, *args: str, env: dict | None = None):
    if lang == "python":
        return run([sys.executable, "quickstart.py", *args], ROOT / "quickstart/python", env)
    return run(["node", "quickstart.ts", *args], TS_DIR, env)


@pytest.mark.parametrize("lang", LANGS)
def test_quickstart_dry_run_signs_nothing(api, key, lang):
    r = quickstart(lang, env={"PRIVATE_KEY": key})
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"Price: {FG_USD} USDC on eip155:8453" in r.stdout and "Dry run" in r.stdout
    assert signed() == [] and not api.pending.exists()


@pytest.mark.parametrize("lang", LANGS)
def test_quickstart_pays_the_advertised_price_to_swaphunt(api, key, lang):
    r = quickstart(lang, "--pay", env={"PRIVATE_KEY": key})
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"This run cost {FG_USD}" in r.stdout
    assert [(p["amount"], p["to"].lower()) for p in fake_swaphunt.paid_log] == [(FG_AMOUNT, PAY_TO.lower())]
    assert json.loads(api.pending.read_text())["entries"] == [], "a settled payment leaves nothing pending"


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("knobs, reason", [
    ({"FAKE_SWITCH_PAY_TO": OTHER_PAY_TO}, "terms"),        # the paid 402 asks for another address
    ({"FAKE_SWITCH_PRICE_FACTOR": "20"}, "terms"),          # the paid 402 asks 20x what the quickstart showed
    ({"FAKE_SWITCH_PRICE_FACTOR": "2"}, "terms"),           # even 2x: never more than the advertised price
])
def test_quickstart_never_signs_other_terms_than_shown(api, key, monkeypatch, lang, knobs, reason):
    for k, v in knobs.items():
        monkeypatch.setenv(k, v)
    r = quickstart(lang, "--pay", env={"PRIVATE_KEY": key})
    assert r.returncode != 0 and "Not paid" in r.stdout + r.stderr, r.stdout + r.stderr
    assert signed() == [] and fake_swaphunt.paid_log == []


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("knobs, reason", [
    ({"FAKE_PAY_TO": OTHER_PAY_TO}, "not in the allowlist"),
    ({"FAKE_PRICE_FACTOR": "2"}, "more than the advertised"),
    ({"FAKE_PAYMENT_FLOW": "upfront"}, "upfront"),
])
def test_quickstart_refuses_before_signing(api, key, monkeypatch, lang, knobs, reason):
    for k, v in knobs.items():
        monkeypatch.setenv(k, v)
    r = quickstart(lang, "--pay", env={"PRIVATE_KEY": key})
    assert r.returncode != 0 and reason in r.stdout + r.stderr, r.stdout + r.stderr
    assert signed() == [] and fake_swaphunt.paid_log == []
    dry = quickstart(lang, env={"PRIVATE_KEY": key})
    assert reason in dry.stdout + dry.stderr, "the dry run shows the refusal as well"


@pytest.mark.parametrize("lang", LANGS)
def test_quickstart_retry_after_lost_response_never_pays_twice(api, key, monkeypatch, lang):
    monkeypatch.setenv("FAKE_SETTLE_THEN_STATUS", "504")  # paid, then the response is lost
    first = quickstart(lang, "--pay", env={"PRIVATE_KEY": key})
    assert first.returncode != 0 and "outcome is unknown" in first.stdout + first.stderr
    assert len(fake_swaphunt.paid_log) == 1
    monkeypatch.delenv("FAKE_SETTLE_THEN_STATUS")

    retry = quickstart(lang, "--pay", env={"PRIVATE_KEY": key})  # while the authorization can still settle
    assert retry.returncode != 0 and "outcome is unknown" in retry.stdout + retry.stderr
    assert len(signed()) == 1, "nothing new is signed while an earlier payment is unresolved"

    expire_pending(api.pending)
    reconciled = quickstart(lang, "--pay", env={"PRIVATE_KEY": key})
    out = reconciled.stdout + reconciled.stderr
    assert reconciled.returncode != 0 and "was settled" in out, out
    assert len(signed()) == 1 and len(fake_swaphunt.paid_log) == 1, "the retry of a paid call does not pay again"

    again = quickstart(lang, "--pay", env={"PRIVATE_KEY": key})  # a new, deliberate run pays normally
    assert again.returncode == 0, again.stdout + again.stderr
    assert len(fake_swaphunt.paid_log) == 2


@pytest.mark.parametrize("lang", LANGS)
def test_quickstart_unsettled_payment_is_released_after_expiry(api, key, monkeypatch, lang):
    monkeypatch.setenv("FAKE_STATUS", "503")  # signed, never settled
    first = quickstart(lang, "--pay", env={"PRIVATE_KEY": key})
    assert first.returncode != 0 and "outcome is unknown" in first.stdout + first.stderr
    monkeypatch.delenv("FAKE_STATUS")
    expire_pending(api.pending)
    second = quickstart(lang, "--pay", env={"PRIVATE_KEY": key})
    assert second.returncode == 0, second.stdout + second.stderr
    assert "never settled" in second.stdout + second.stderr
    assert len(signed()) == 2 and len(fake_swaphunt.paid_log) == 1


@pytest.mark.parametrize("lang", LANGS)
def test_quickstart_stays_blocked_while_the_rpc_cannot_reconcile(api, key, monkeypatch, lang):
    monkeypatch.setenv("FAKE_STATUS", "503")
    quickstart(lang, "--pay", env={"PRIVATE_KEY": key})
    monkeypatch.delenv("FAKE_STATUS")
    expire_pending(api.pending)
    monkeypatch.setenv("FAKE_RPC_STATUS", "503")
    r = quickstart(lang, "--pay", env={"PRIVATE_KEY": key})
    assert r.returncode != 0 and "could not check" in r.stdout + r.stderr, r.stdout + r.stderr
    assert len(signed()) == 1


@pytest.mark.parametrize("lang", LANGS)
def test_quickstart_reuses_the_payment_identifier_when_the_api_offers_it(api, key, monkeypatch, lang):
    monkeypatch.setenv("FAKE_PAYMENT_ID", "1")
    monkeypatch.setenv("FAKE_STATUS", "503")
    quickstart(lang, "--pay", env={"PRIVATE_KEY": key})
    monkeypatch.delenv("FAKE_STATUS")
    expire_pending(api.pending)
    r = quickstart(lang, "--pay", env={"PRIVATE_KEY": key})
    assert r.returncode == 0, r.stdout + r.stderr
    ids = [s["payment_id"] for s in signed()]
    assert len(ids) == 2 and ids[0] and ids[0] == ids[1], "the retry of the same call keeps its payment id"
    assert fake_swaphunt.paid_log[0]["payment_id"] == ids[0]


@pytest.mark.parametrize("lang", LANGS)
def test_no_payment_identifier_unless_the_api_declares_it(api, key, lang):
    r = quickstart(lang, "--pay", env={"PRIVATE_KEY": key})
    assert r.returncode == 0 and signed()[0]["payment_id"] is None


# --- alert-bot ------------------------------------------------------------------

def alert(*args, env: dict | None = None, tmp: Path):
    base = {"ALERT_ABOVE": "1000000000", "TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1",
            "ALERT_STATE_FILE": str(tmp / "alert-state.json")}
    return run([sys.executable, "alert.py", *args], ROOT / "alert-bot", {**base, **(env or {})})


def test_alert_pays_the_advertised_price_once(api, key):
    r = alert("--pay", "--once", env={"PRIVATE_KEY": key}, tmp=api.tmp)
    assert r.returncode == 0, r.stdout + r.stderr
    assert [p["amount"] for p in fake_swaphunt.paid_log] == [PRICE_AMOUNT]


@pytest.mark.parametrize("knob, value", [("FAKE_SWITCH_PAY_TO", OTHER_PAY_TO), ("FAKE_PAY_TO", OTHER_PAY_TO),
                                          ("FAKE_PRICE_FACTOR", "2"), ("FAKE_PAYMENT_FLOW", "upfront")])
def test_alert_refuses_other_terms(api, key, monkeypatch, knob, value):
    monkeypatch.setenv(knob, value)
    r = alert("--pay", "--once", env={"PRIVATE_KEY": key}, tmp=api.tmp)
    assert r.returncode != 0, r.stdout + r.stderr
    assert signed() == [] and fake_swaphunt.paid_log == []


def test_alert_lost_response_blocks_the_next_round(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_SETTLE_THEN_STATUS", "504")
    first = alert("--pay", "--once", env={"PRIVATE_KEY": key}, tmp=api.tmp)
    assert first.returncode != 0 and "outcome is unknown" in first.stdout + first.stderr
    monkeypatch.delenv("FAKE_SETTLE_THEN_STATUS")
    second = alert("--pay", "--once", env={"PRIVATE_KEY": key}, tmp=api.tmp)
    assert second.returncode != 0 and "outcome is unknown" in second.stdout + second.stderr
    assert len(signed()) == 1 and len(fake_swaphunt.paid_log) == 1


def test_alert_keeps_a_settled_payment_counted_when_the_body_is_unreadable(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_BAD_BODY", "1")
    r = alert("--pay", "--once", env={"PRIVATE_KEY": key}, tmp=api.tmp)
    assert r.returncode != 0 and "could not be read" in r.stderr, r.stdout + r.stderr
    assert f"This run cost {PRICE_USD}." in r.stdout, "a settled payment is never released from the cap"
    assert len(fake_swaphunt.paid_log) == 1


# --- daily-brief ------------------------------------------------------------------

def brief(*args, env: dict | None = None):
    return run([sys.executable, "brief.py", *args], ROOT / "daily-brief",
               {"LLM_PROVIDER": "none", "DELIVERY": "stdout", **(env or {})})


def test_brief_pays_each_endpoint_its_advertised_price(api, key):
    r = brief("--pay", env={"PRIVATE_KEY": key})
    assert r.returncode == 0, r.stdout + r.stderr
    assert [p["amount"] for p in fake_swaphunt.paid_log] == [AMOUNT[p] for p in (
        "/v1/market/fear-greed/compare", "/v1/market/halving", "/v1/context/session", "/v1/context/weekend-liquidity")]
    assert json.loads(api.pending.read_text())["entries"] == []


@pytest.mark.parametrize("knob, value", [("FAKE_SWITCH_PAY_TO", OTHER_PAY_TO), ("FAKE_PAY_TO", OTHER_PAY_TO),
                                          ("FAKE_PRICE_FACTOR", "2"), ("FAKE_PAYMENT_FLOW", "upfront")])
def test_brief_refuses_other_terms(api, key, monkeypatch, knob, value):
    monkeypatch.setenv(knob, value)
    r = brief("--pay", env={"PRIVATE_KEY": key, "MAX_SPEND_USD": "1"})
    assert r.returncode != 0, r.stdout + r.stderr
    assert signed() == [] and fake_swaphunt.paid_log == []


def test_brief_rerun_after_lost_response_never_pays_twice(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_SETTLE_THEN_STATUS", "504")
    first = brief("--pay", env={"PRIVATE_KEY": key})
    assert first.returncode != 0 and "outcome is unknown" in first.stdout + first.stderr
    monkeypatch.delenv("FAKE_SETTLE_THEN_STATUS")
    rerun = brief("--pay", env={"PRIVATE_KEY": key})
    assert rerun.returncode != 0 and len(signed()) == 1 and len(fake_swaphunt.paid_log) == 1
    expire_pending(api.pending)
    reconciled = brief("--pay", env={"PRIVATE_KEY": key})
    assert reconciled.returncode != 0 and "was settled" in reconciled.stdout + reconciled.stderr
    assert len(fake_swaphunt.paid_log) == 1


# --- MCP server ---------------------------------------------------------------------

def mcp_env(extra: dict | None = None) -> dict:
    return {**os.environ, "PYTHONPATH": str(ROOT / "mcp-server/src"), **OFFLINE, **(extra or {})}


async def _mcp(env: dict, calls: list[tuple[str, dict]], concurrent: bool = False):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, args=["-m", "swaphunt_mcp"], env=mcp_env(env))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as s:
            await s.initialize()
            results: list = [None] * len(calls)

            async def one(i, name, args):
                results[i] = json.loads((await s.call_tool(name, args)).content[0].text)
            if concurrent:
                async with anyio.create_task_group() as tg:
                    for i, (name, args) in enumerate(calls):
                        tg.start_soon(one, i, name, args)
            else:
                for i, (name, args) in enumerate(calls):
                    await one(i, name, args)
            return results


def mcp(env: dict, calls: list[tuple[str, dict]], concurrent: bool = False):
    return anyio.run(_mcp, env, calls, concurrent)


def test_mcp_pays_only_swaphunt_without_any_setting(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_PAY_TO", OTHER_PAY_TO)
    (res,) = mcp({"X402_PAY": "1", "PRIVATE_KEY": key}, [("get_fear_greed", {})])
    assert res["error"].startswith(f"Refused: /v1/market/fear-greed asks for payment to {OTHER_PAY_TO}")
    assert signed() == []


def test_mcp_empty_allowlist_pays_no_one(api, key):
    (res,) = mcp({"X402_PAY": "1", "PRIVATE_KEY": key, "PAYTO_ALLOWLIST": ""}, [("get_fear_greed", {})])
    assert res["error"].startswith("Refused:") and "allowlist is empty" in res["error"]
    assert signed() == []


def test_mcp_refuses_upfront(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_PAYMENT_FLOW", "upfront")
    (res,) = mcp({"X402_PAY": "1", "PRIVATE_KEY": key}, [("get_fear_greed", {})])
    assert res["error"].startswith("Refused:") and "upfront" in res["error"]
    assert signed() == []


def test_mcp_unknown_outcome_blocks_new_payments_in_the_session_and_after_restart(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_SETTLE_THEN_STATUS", "504")
    env = {"X402_PAY": "1", "PRIVATE_KEY": key}
    first, retry, other = mcp(env, [("get_fear_greed", {}), ("get_fear_greed", {}), ("get_halving", {})])
    assert first["error"].startswith(f"Possibly paid {FG_USD}")
    for res in (retry, other):
        assert res["error"].startswith("Not paid:") and "outcome is unknown" in res["error"]
    assert len(signed()) == 1
    monkeypatch.delenv("FAKE_SETTLE_THEN_STATUS")
    (restarted,) = mcp(env, [("get_fear_greed", {})])  # a new server process remembers it
    assert "outcome is unknown" in restarted["error"] and len(signed()) == 1
    expire_pending(api.pending)
    reconciled, fresh = mcp(env, [("get_fear_greed", {}), ("get_fear_greed", {})])
    assert reconciled["error"].startswith("Not paid:") and "was settled" in reconciled["error"]
    assert fresh["cost_usd"] == int(FG_AMOUNT) / 1e6 and len(fake_swaphunt.paid_log) == 2


def test_mcp_overlapping_identical_calls_pay_once(api, key, monkeypatch):
    monkeypatch.setenv("FAKE_PAID_DELAY", "1.5")
    results = mcp({"X402_PAY": "1", "PRIVATE_KEY": key},
                  [("get_fear_greed", {}), ("get_fear_greed", {}), ("get_halving", {})], concurrent=True)
    paid = [r for r in results if "cost_usd" in r]
    refused = [r for r in results if "error" in r]
    assert len(paid) == 2 and len(refused) == 1, results
    assert "already being paid" in refused[0]["error"]
    assert sorted(p["path"] for p in fake_swaphunt.paid_log) == ["/v1/market/fear-greed", "/v1/market/halving"]


# --- README snippets and advertised prices ------------------------------------------

def readme_snippet(lang: str) -> str:
    text = (ROOT / "quickstart/README.md").read_text()
    start = text.index(f"```{lang}\n") + len(f"```{lang}\n")
    return text[start:text.index("```", start)]


def run_snippet(lang: str, url: str, key: str) -> subprocess.CompletedProcess:
    code = readme_snippet(lang).replace("https://x402.swaphunt.dev", url)
    key = key if key.startswith("0x") else "0x" + key  # the snippets expect a 0x-prefixed key
    if lang == "python":
        return run([sys.executable, "-c", code], ROOT / "quickstart/python", {"PRIVATE_KEY": key})
    return subprocess.run(["node", "--input-type=module-typescript", "-"], input=code, cwd=TS_DIR, text=True,
                          capture_output=True, timeout=120, env={**os.environ, **OFFLINE, "PRIVATE_KEY": key})


SNIPPETS = ["python", pytest.param("typescript", marks=pytest.mark.skipif(
    not HAVE_TS, reason="needs node and `npm ci` in quickstart/typescript"))]


@pytest.mark.parametrize("lang", SNIPPETS)
def test_readme_snippet_pays_the_advertised_price_to_swaphunt(api, key, lang):
    r = run_snippet(lang, api.url, key)
    assert r.returncode == 0, r.stdout + r.stderr
    assert [(p["amount"], p["to"].lower()) for p in fake_swaphunt.paid_log] == [(FG_AMOUNT, PAY_TO.lower())]


@pytest.mark.parametrize("lang", SNIPPETS)
@pytest.mark.parametrize("knob, value", [("FAKE_PAY_TO", OTHER_PAY_TO), ("FAKE_PRICE_FACTOR", "2"),
                                          ("FAKE_PRICE_FACTOR", "20"), ("FAKE_PAYMENT_FLOW", "upfront")])
def test_readme_snippet_signs_nothing_else(api, key, monkeypatch, lang, knob, value):
    monkeypatch.setenv(knob, value)
    r = run_snippet(lang, api.url, key)
    # Refused by the snippet's own policy or spend cap, not by some other failure.
    assert r.returncode != 0 and ("filtered out by policies" in r.stderr or "max_amount_per_payment" in r.stderr
                                  or "maxAmountPerPayment" in r.stderr), r.stderr[-500:]
    assert signed() == [] and fake_swaphunt.paid_log == []


def test_advertised_prices_in_the_examples_match_the_api():
    import re
    live = {e["path"]: int(e["amount"]) for e in FIXTURE["endpoints"]}  # snapshot of the live 402s
    assert re.search(r"^PRICE = (\d+)", (ROOT / "quickstart/python/quickstart.py").read_text(), re.M)[1] == str(
        live["/v1/market/fear-greed"])
    assert re.search(r"^const PRICE = (\d+)n;", (TS_DIR / "quickstart.ts").read_text(), re.M)[1] == str(
        live["/v1/market/fear-greed"])
    assert re.search(r"^PRICE = (\d+)", (ROOT / "alert-bot/alert.py").read_text(), re.M)[1] == str(
        live["/v1/tools/price"])
    brief = re.findall(r'^\s+\("(/v1/[^"]+)", \{[^}]*\}, (\d+)\),$', (ROOT / "daily-brief/brief.py").read_text(), re.M)
    assert len(brief) == 4 and all(int(amount) == live[path] for path, amount in brief)
    for lang in ("python", "typescript"):
        assert re.search(r"PRICE = (\d+)n?;?", readme_snippet(lang))[1] == str(live["/v1/market/fear-greed"])


SECRET_RPC = "http://user:hunter2@127.0.0.1:9/v2/RPCKEY123?apikey=QUERYKEY456"  # a dead port, like a keyed provider URL


def _assert_rpc_secrets_hidden(text: str) -> None:
    assert "could not check" in text, text
    assert "127.0.0.1" in text, "the host is named so the user knows which RPC failed"
    for secret in ("hunter2", "RPCKEY123", "QUERYKEY456", "user:"):
        assert secret not in text, f"the RPC URL's {secret!r} leaked into the message"


def test_rpc_url_secrets_never_reach_the_output(api, key, monkeypatch):
    # Keyed RPC providers put the API key in the path or query: only scheme and host may be shown.
    monkeypatch.setenv("FAKE_STATUS", "503")
    quickstart("python", "--pay", env={"PRIVATE_KEY": key})
    monkeypatch.delenv("FAKE_STATUS")
    expire_pending(api.pending)
    r = quickstart("python", "--pay", env={"PRIVATE_KEY": key, "BASE_RPC_URL": SECRET_RPC})
    _assert_rpc_secrets_hidden(r.stdout + r.stderr)
    (res,) = mcp({"X402_PAY": "1", "PRIVATE_KEY": key, "BASE_RPC_URL": SECRET_RPC}, [("get_fear_greed", {})])
    _assert_rpc_secrets_hidden(res["error"])
    assert len(signed()) == 1
