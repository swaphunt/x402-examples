"""One x402 call to SwapHunt. Dry run by default; pass --pay (or X402_PAY=1) to pay.

It pays only what it shows: the advertised price ($0.005), in USDC on Base, to SwapHunt's own address,
and never twice for one call (see x402_guard.py, which ships next to this file).
"""
import asyncio, os, sys

import httpx
from eth_account import Account
from x402.http import decode_payment_required_header, decode_payment_response_header
from x402.http.clients import x402HttpxClient
from x402.mechanisms.evm import EthAccountSigner
from x402.schemas.errors import NoMatchingRequirementsError

from x402_guard import PaymentBlocked, PendingPayments, guarded_client, refusal, usd

BASE = (os.getenv("SWAPHUNT_API_URL") or "https://x402.swaphunt.dev").rstrip("/")  # override only for tests
PATH = "/v1/market/fear-greed"
PRICE = 5000  # the advertised price in USDC atomic units ($0.005, docs/endpoints.md): never pay more
PAY = "--pay" in sys.argv or os.getenv("X402_PAY") == "1"
PENDING = os.getenv("X402_PENDING_FILE") or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".x402-pending.json")


async def main() -> None:
    async with httpx.AsyncClient() as http:  # unpaid request -> 402 with the price
        accepts = decode_payment_required_header((await http.get(BASE + PATH)).headers["PAYMENT-REQUIRED"]).accepts
    reasons = [refusal(r, PRICE) for r in accepts]
    if None not in reasons:  # nothing on offer that this script would sign
        sys.exit(f"Not paying: {reasons[0]}.")
    req = accepts[reasons.index(None)]
    print(f"Price: {usd(req.amount)} USDC on {req.network}, payTo {req.pay_to}")
    if not PAY:
        return print("Dry run: nothing paid. Re-run with --pay to pay.")
    if not os.getenv("PRIVATE_KEY"):
        sys.exit("Set PRIVATE_KEY (a dedicated wallet with a few dollars of USDC on Base).")

    pending = PendingPayments(PENDING)
    try:
        entry, notes = pending.begin(f"GET {PATH}")
    except PaymentBlocked as e:
        sys.exit(f"Not paid: {e}.")
    for note in notes:
        print(note)
    signer = EthAccountSigner(Account.from_key(os.environ["PRIVATE_KEY"]))
    resp, settled = None, False
    try:
        async with x402HttpxClient(guarded_client(signer, PRICE, pending, entry, quote=req), timeout=60) as http:
            resp = await http.get(BASE + PATH)
        receipt = resp.headers.get("PAYMENT-RESPONSE")
        settled = resp.status_code == 200 and bool(receipt) and decode_payment_response_header(receipt).success
    except Exception as e:
        if isinstance(e, NoMatchingRequirementsError) or isinstance(e.__cause__, NoMatchingRequirementsError):
            pending.finish(entry, settled=False)
            sys.exit(f"Not paid: the payment terms changed since the price was shown ({e}).")
    if pending.finish(entry, settled):
        sys.exit("Possibly paid, no data: the outcome is unknown. Nothing new will be signed until it is "
                 f"reconciled (automatically, once the authorization has expired). Journal: {pending.path}")
    if not settled:
        sys.exit(f"Not paid: HTTP {resp.status_code if resp is not None else 'error'}.")
    print(resp.status_code, resp.json())
    tx = decode_payment_response_header(receipt).transaction
    print(f"This run cost {usd(req.amount)} (tx https://basescan.org/tx/{tx})")


asyncio.run(main())
