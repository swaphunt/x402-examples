"""Price alert: poll one SwapHunt endpoint via x402 and send a Telegram message when a threshold is crossed.

Dry run by default: shows the price per check and the expected cost per day, then stops.
Pass --pay (or X402_PAY=1) to start polling. --once does a single check (for cron).
The last state (past the threshold or not) is kept in a small file, so --once runs from
cron alert only on a new crossing.

Each check pays at most the advertised price, in USDC on Base, to SwapHunt's own address. A check whose
payment outcome is unknown (timeout, lost response) stops new payments until it is reconciled, so a
retry never pays twice (x402_guard.py, next to this file).
"""
import asyncio
import json
import os
import sys
import time

import httpx
from eth_account import Account
from x402.http import decode_payment_required_header, decode_payment_response_header
from x402.http.clients import x402HttpxClient
from x402.mechanisms.evm import EthAccountSigner
from x402.schemas.errors import NoMatchingRequirementsError

from x402_guard import PaymentBlocked, PendingPayments, guarded_client, max_spend_from_env, refusal

BASE = (os.getenv("SWAPHUNT_API_URL") or "https://x402.swaphunt.dev").rstrip("/")  # override only for tests
URL = BASE + "/v1/tools/price"
PRICE = 1000  # the advertised price per check in USDC atomic units ($0.001, docs/endpoints.md)
ASSET = os.getenv("ALERT_ASSET") or "BTC"
BELOW = float(os.environ["ALERT_BELOW"]) if os.getenv("ALERT_BELOW") else None
ABOVE = float(os.environ["ALERT_ABOVE"]) if os.getenv("ALERT_ABOVE") else None
INTERVAL_MIN = float(os.getenv("ALERT_INTERVAL_MIN") or "15")
try:
    MAX_SPEND = max_spend_from_env()  # a finite number >= 0; empty counts as unset
except ValueError as e:
    sys.exit(str(e))
PAY = "--pay" in sys.argv or os.getenv("X402_PAY") == "1"
ONCE = "--once" in sys.argv
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.expanduser(os.getenv("ALERT_STATE_FILE") or os.path.join(HERE, ".alert-state.json"))
PENDING = PendingPayments(os.getenv("X402_PENDING_FILE") or os.path.join(HERE, ".x402-pending.json"))


def stop(msg: str) -> None:
    print(msg, file=sys.stderr)
    sys.exit(1)


def quote():
    """Unpaid request -> 402. Returns the payment option this bot would sign (USDC on Base, to SwapHunt)."""
    r = httpx.get(URL, params={"asset": ASSET}, timeout=30)
    if r.status_code != 402:
        stop(f"expected 402, got {r.status_code}")
    accepts = decode_payment_required_header(r.headers["PAYMENT-REQUIRED"]).accepts
    reasons = [refusal(req, PRICE) for req in accepts]
    if None not in reasons:
        stop(f"Not paying: {reasons[0]}.")
    return accepts[reasons.index(None)]


class Unknown(Exception):
    """A payment was signed and its outcome is unknown."""


class NotSigned(Exception):
    """Nothing was signed, so nothing was paid."""


async def pay_and_fetch(q, key: str) -> dict:
    """Pay exactly the quoted amount (at most the advertised price, to SwapHunt) and return the price data."""
    entry, notes = PENDING.begin(key)  # PaymentBlocked: nothing signed
    for note in notes:
        print(note, file=sys.stderr)
    r, settled, error = None, False, None
    try:
        client = guarded_client(EthAccountSigner(Account.from_key(os.environ["PRIVATE_KEY"])), PRICE, PENDING, entry,
                                quote=q)
        async with x402HttpxClient(client, timeout=60) as http:
            r = await http.get(URL, params={"asset": ASSET})
        receipt = r.headers.get("PAYMENT-RESPONSE")
        settled = r.status_code == 200 and bool(receipt) and decode_payment_response_header(receipt).success
    except Exception as e:
        error = e
    if PENDING.finish(entry, settled):
        raise Unknown("the outcome is unknown")
    if not settled:  # the journal shows nothing was signed
        raise NotSigned(f"{type(error).__name__}: {error}" if error else f"HTTP {r.status_code}") from error
    return r.json()  # paid: if this fails, the payment still counts


def telegram(text: str) -> bool:
    """Send the alert; True if Telegram accepted it. Errors never print the URL, which contains the bot token."""
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage"
    try:
        r = httpx.post(url, json={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text}, timeout=30)
        if r.is_error:
            print(f"Telegram failed: HTTP {r.status_code}", file=sys.stderr)
        return not r.is_error
    except httpx.HTTPError as e:
        print(f"Telegram failed: {type(e).__name__}", file=sys.stderr)
        return False


def load_alerted(rule: str) -> bool:
    """True if the last check was already past this threshold and the alert went out."""
    try:
        with open(STATE_FILE) as f:
            state = json.load(f)
        return state.get("rule") == rule and state.get("alerted") is True
    except (OSError, ValueError):
        return False  # no state yet, or unreadable: treat as not alerted


def save_alerted(rule: str, alerted: bool) -> None:
    with open(STATE_FILE, "w") as f:
        json.dump({"rule": rule, "alerted": alerted, "updated": time.strftime("%Y-%m-%dT%H:%M:%S")}, f)


def crossed(price: float) -> str | None:
    if BELOW is not None and price < BELOW:
        return f"{ASSET} is ${price:,.2f}, below your alert level ${BELOW:,.2f}"
    if ABOVE is not None and price > ABOVE:
        return f"{ASSET} is ${price:,.2f}, above your alert level ${ABOVE:,.2f}"
    return None


def main() -> None:
    if (BELOW is None) == (ABOVE is None):
        stop("Set exactly one threshold: ALERT_BELOW or ALERT_ABOVE (e.g. ALERT_BELOW=75000).")
    q = quote()
    price_per_check = int(q.amount) / 1e6
    checks_per_day = 1440 / INTERVAL_MIN
    rule = f"below ${BELOW:,.0f}" if BELOW is not None else f"above ${ABOVE:,.0f}"
    print(f"Alert: {ASSET} {rule}, checked every {INTERVAL_MIN:g} min via {URL}")
    print(f"Price per check: ${price_per_check:.3f} USDC on {q.network}, payTo {q.pay_to}")
    print(f"Expected cost: ${price_per_check * checks_per_day:.3f} per day ({checks_per_day:g} checks), "
          f"cap MAX_SPEND_USD={MAX_SPEND:g} per run (about {MAX_SPEND / price_per_check:.0f} checks)")
    if not PAY:
        print("Dry run: nothing paid. Re-run with --pay to start polling.")
        return
    for var in ("PRIVATE_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        if not os.getenv(var):
            stop(f"Set {var}.")
    if PRICE / 1e6 > MAX_SPEND:
        stop(f"One check costs ${PRICE / 1e6:.3f}, more than MAX_SPEND_USD={MAX_SPEND:g}. Not paying.")

    state_rule = f"{ASSET} {rule}"  # a changed asset or threshold starts fresh
    spent, alerted = 0.0, load_alerted(state_rule)
    while True:
        q = quote()
        price = int(q.amount) / 1e6
        if spent + price > MAX_SPEND:
            stop(f"Stopping: next check would bring spending to ${spent + price:.3f}, over MAX_SPEND_USD={MAX_SPEND:g}.")
        spent += price  # counted before paying; released only if nothing was signed
        # One check per interval slot is one call: a rerun in the same slot is a retry of it.
        key = f"GET /v1/tools/price?asset={ASSET} slot {int(time.time() // (INTERVAL_MIN * 60))}"
        failed = True
        try:
            data = asyncio.run(pay_and_fetch(q, key))
        except PaymentBlocked as e:
            spent -= price
            print(f"Not paid: {e}.", file=sys.stderr)
        except Unknown:
            print(f"Possibly paid ${price:.3f}, no data: the outcome is unknown. No new check is paid until it is "
                  f"reconciled (automatically, once the authorization has expired). Journal: {PENDING.path}",
                  file=sys.stderr)
        except NotSigned as e:
            spent -= price
            cause = e.__cause__
            if isinstance(cause, NoMatchingRequirementsError) or isinstance(getattr(cause, "__cause__", None),
                                                                            NoMatchingRequirementsError):
                print(f"Not paid: price or terms changed ({cause})", file=sys.stderr)
            else:
                print(f"Not paid: {e}", file=sys.stderr)
        except Exception as e:  # paid, but the response could not be read: it stays counted
            print(f"Paid ${price:.3f}, but the response could not be read: {type(e).__name__}", file=sys.stderr)
        else:
            failed = False
            message = crossed(data["price"])
            stamp = time.strftime("%Y-%m-%d %H:%M")
            print(f"{stamp}  {ASSET} ${data['price']:,.2f}  paid ${price:.3f}  run total ${spent:.3f}"
                  + ("  ALERT" if message else ""))
            if not message:
                alerted = False  # back on the safe side: the next crossing alerts again
            elif not alerted:
                # Alert once per crossing. If delivery fails, the next check tries again.
                alerted = telegram(f"{message}. (SwapHunt x402 price check, not investment advice)")
            save_alerted(state_rule, alerted)
        if ONCE:
            print(f"This run cost ${spent:.3f}.")
            if failed:
                sys.exit(1)  # cron sees the failure
            return
        time.sleep(INTERVAL_MIN * 60)


if __name__ == "__main__":
    main()
