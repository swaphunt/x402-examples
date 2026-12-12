# Quickstart: your first paid x402 call

One call to SwapHunt's `/v1/market/fear-greed` endpoint for $0.001 in USDC on Base. No account and no API key: the payment is the credential.

The paid call itself is only a few lines. They pay only what this page says: the advertised $0.001, in USDC on Base, to SwapHunt's own address. Without the policy, the x402 client would sign whatever a 402 asks for, up to its default cap of $1, to any address and on any EVM network.

**Python**

```python
import asyncio, os
from eth_account import Account
from x402 import x402Client
from x402.http.clients import x402HttpxClient
from x402.mechanisms.evm import EthAccountSigner
from x402.mechanisms.evm.exact.register import register_exact_evm_client

ALLOWLIST = {"0xd6b585dd2f48263d08fb75ea28c1598d845d23a8"}  # SwapHunt's payTo; an empty set pays no one
PRICE = 1000  # the advertised $0.001 in USDC units (6 decimals): never pay more
USDC_ON_BASE = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"

def swaphunt_only(version, reqs):
    return [r for r in reqs if version == 2 and r.scheme == "exact" and r.network == "eip155:8453"
            and r.asset.lower() == USDC_ON_BASE and r.pay_to.lower() in ALLOWLIST and int(r.amount) <= PRICE
            and (r.extra or {}).get("paymentFlow") in (None, "authorization")]

async def main():
    client = x402Client().set_spend_controls({"max_amount_per_payment": "$0.001"})
    client.register_policy(swaphunt_only)
    signer = EthAccountSigner(Account.from_key(os.environ["PRIVATE_KEY"]))
    register_exact_evm_client(client, signer, networks="eip155:8453")
    async with x402HttpxClient(client) as http:
        print((await http.get("https://x402.swaphunt.dev/v1/market/fear-greed")).json())

asyncio.run(main())
```

**TypeScript**

```typescript
import { wrapFetchWithPaymentFromConfig } from "@x402/fetch";
import { ExactEvmScheme } from "@x402/evm";
import { privateKeyToAccount } from "viem/accounts";

const ALLOWLIST = new Set(["0xd6b585dd2f48263d08fb75ea28c1598d845d23a8"]); // SwapHunt's payTo; empty pays no one
const PRICE = 1000n; // the advertised $0.001 in USDC units (6 decimals): never pay more
const USDC_ON_BASE = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913";
const swaphuntOnly = (version: number, reqs: any[]) => reqs.filter((r) => version === 2 && r.scheme === "exact"
  && r.network === "eip155:8453" && r.asset.toLowerCase() === USDC_ON_BASE && ALLOWLIST.has(r.payTo.toLowerCase())
  && BigInt(r.amount) <= PRICE && [undefined, "authorization"].includes(r.extra?.paymentFlow));

const account = privateKeyToAccount(process.env.PRIVATE_KEY as `0x${string}`);
const fetchWithPayment = wrapFetchWithPaymentFromConfig(fetch, {
  schemes: [{ network: "eip155:8453", client: new ExactEvmScheme(account) }],
  policies: [swaphuntOnly],
  spendControls: { maxAmountPerPayment: "$0.001" },
});
const res = await fetchWithPayment("https://x402.swaphunt.dev/v1/market/fear-greed");
console.log(await res.json());
```

These snippets make one call and never retry. If one fails after signing (a timeout, say), do not simply run it again: the payment may still settle, and a new run signs a second one. Check the wallet on basescan.org first.

The full quickstart adds a dry run, cost reporting and that check, automatically:
[`python/quickstart.py`](python/quickstart.py) and [`typescript/quickstart.ts`](typescript/quickstart.ts).

## Before you start

Use a dedicated wallet with a few dollars of USDC on Base mainnet. Never your main wallet.
The facilitator pays the gas, so the wallet only needs USDC.

```bash
export PRIVATE_KEY=0x...   # or put it in ../.env (see ../.env.example)
```

The scripts never pay unless you ask them to:

| Setting | Default | Effect |
|---|---|---|
| `--pay` or `X402_PAY=1` | off | Without it, the script only shows the price (dry run). With it, it pays real USDC on Base mainnet. |

What the scripts pay, and to whom, is fixed in the code, not taken from the API:

- **At most the advertised price** ($0.001 for this endpoint). A 402 that asks for more is refused before anything is signed.
- **Only SwapHunt's own address** (`0xD6b585DD2F48263D08FB75EA28c1598d845d23a8`, the payTo allowlist). Any other payTo is refused; an empty allowlist pays no one.
- **Only exact USDC on Base**, and only `paymentFlow` `authorization` (an `upfront` payment settles before the data is sent), as an EIP-3009 authorization valid for at most 300 seconds (`maxTimeoutSeconds` 1 to 300).
- **No redirects.** Neither the unpaid request nor the paid one follows a redirect, so the payment goes only to the URL that was shown.
- **Exactly the terms shown.** The paid request may not change the amount or payTo of the dry run.
- **Never twice for one call.** Every signed payment is written to `.x402-pending.json` (or `X402_PENDING_FILE`) before it is sent and removed when the API confirms it. If a run fails after signing (timeout, lost response), the next run signs nothing until the outcome is known: once the authorization has expired (at most a few minutes), the script asks the USDC contract on Base (`BASE_RPC_URL`, default `https://mainnet.base.org`, read-only) whether it was used. If it was, that run pays nothing and says so; if not, it goes on. If the API offers the `payment-identifier` extension, the payment carries an id that stays the same across attempts.

There is no testnet endpoint: `--pay` always spends real USDC on Base mainnet. The repository's tests use a local fake API and a fake Base RPC, never real money.

## Python

Requires Python 3.10+.

```bash
cd python
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.txt
.venv/bin/python quickstart.py          # dry run
.venv/bin/python quickstart.py --pay    # pays $0.001
```

## TypeScript

Requires Node.js 22.18+ (runs `.ts` files directly, no build step).

```bash
cd typescript
npm install
node quickstart.ts          # dry run
node quickstart.ts --pay    # pays $0.001
```

## Expected output

Dry run (both languages):

```
Price: $0.001 USDC on eip155:8453, payTo 0x<swaphunt-address>
Dry run: nothing paid. Re-run with --pay to pay.
```

Paid call (Python; TypeScript prints the same data as a JS object):

```
Price: $0.001 USDC on eip155:8453, payTo 0x<swaphunt-address>
200 {'value': 30, 'label': 'Fear', 'timestamp': '2026-10-31T00:00:00', 'source': 'alternative.me', 'attribution': 'Data provided by Alternative.me Crypto Fear & Greed Index'}
This run cost $0.001 (tx https://basescan.org/tx/0x<transaction-hash>)
```

Open the basescan link to see the USDC transfer on-chain.

## What happens under the hood

1. The script calls the endpoint without payment and gets `402 Payment Required`.
   The `PAYMENT-REQUIRED` header is base64 JSON with the price, network, asset and `payTo` address.
2. The x402 client checks the terms against the policy above, then signs a USDC transfer authorization (EIP-3009) for exactly that amount. The script writes it to its journal.
3. The script retries with the signed payment in the `PAYMENT-SIGNATURE` header.
4. A facilitator (Coinbase CDP) settles the payment on Base and the API returns `200` with the data.
   The `PAYMENT-RESPONSE` header contains the transaction hash.

All 19 endpoints and their prices: [`../docs/endpoints.md`](../docs/endpoints.md).
