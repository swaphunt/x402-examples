# SwapHunt x402 examples

[![swaphunt/x402-examples MCP server](https://glama.ai/mcp/servers/swaphunt/x402-examples/badges/score.svg)](https://glama.ai/mcp/servers/swaphunt/x402-examples)

[SwapHunt](https://swaphunt.dev)'s x402 API sells crypto market context per call (prices, market regime, volatility, funding, coin strength vs BTC and anti-FOMO sanity checks computed from Hyperliquid perpetuals, alt season, the Crypto Fear & Greed Index, the halving countdown, trading session and weekend liquidity), paid in USDC on Base, Polygon, Arbitrum or Solana with the [x402 protocol](https://x402.org). No account, no API key: the payment is the credential.

The examples pay on Base. Every endpoint has the same price on all four networks; see [docs/endpoints.md](docs/endpoints.md) for the network list.

These examples get you from zero to a paid call in a few minutes, and show how to build on it.

## MCP server (swaphunt-mcp)

This repo also holds **swaphunt-mcp**, an MCP server for Claude Desktop, Claude Code, Cursor and other MCP clients: 32 tools: 30 SwapHunt market tools at $0.001-0.005 per call (the built-in prices in `prices.json`), paid in USDC on Base with a session spending cap, plus 2 free tools: `pm_fees`, a local fee calculator for Kalshi and Polymarket, and `get_spending`. Without `X402_PAY=1` it is a dry run that pays nothing.

```bash
uvx swaphunt-mcp            # needs uv: https://docs.astral.sh/uv/
```

Setup per client, settings, the tool list with prices and the hosted free trial: **[mcp-server/README.md](mcp-server/README.md)**. Package: [swaphunt-mcp on PyPI](https://pypi.org/project/swaphunt-mcp/).

## Examples

| Example | Language | What it does | Cost per run |
|---|---|---|---|
| [quickstart](quickstart/) | Python, TypeScript | One paid call to `/v1/market/fear-greed` | $0.001 |
| [daily-brief](daily-brief/) | Python | Fear & Greed with its 1, 7 and 30-day changes, halving countdown, trading session and weekend liquidity, summarized by an LLM and delivered to stdout, Telegram, Discord or email | $0.013 + LLM tokens |
| [mcp-server](mcp-server/) | Python (`uvx swaphunt-mcp`) | 32 tools for Claude and other AI agents: 30 paid SwapHunt tools (Hyperliquid prices, regime, volatility, funding, coin strength, dip/breakout/FOMO checks; Fear & Greed) with a session cap, and 2 free (`pm_fees`, `get_spending`) | $0.001-0.005 per paid tool call |
| [alert-bot](alert-bot/) | Python | Checks one price on an interval and messages you on Telegram when it crosses a threshold | $0.001 per check |

The API has 30 paid endpoints, from $0.001 to $0.005 per call; the live list with parameters is in the [OpenAPI docs](https://x402.swaphunt.dev/docs). Prices, parameters and example responses for the core endpoints: [docs/endpoints.md](docs/endpoints.md).

Fear & Greed data comes from Alternative.me, which asks for attribution next to its data. The responses include an `attribution` field with the text to show.

## Quickstart

You need a wallet with a few dollars of USDC on Base mainnet (see [Security](#security)).

```bash
git clone https://github.com/swaphunt/x402-examples.git
cd x402-examples/quickstart/python
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.txt

.venv/bin/python quickstart.py          # dry run: shows the price, pays nothing

cp ../../.env.example ../../.env        # put your PRIVATE_KEY in ../../.env
set -a; . ../../.env; set +a
.venv/bin/python quickstart.py --pay    # pays $0.001
```

Output of the paid call:

```
Price: $0.001 USDC on eip155:8453, payTo 0x<swaphunt-address>
200 {'value': 30, 'label': 'Fear', 'timestamp': '2026-10-31T00:00:00', 'source': 'alternative.me', ...}
This run cost $0.001 (tx https://basescan.org/tx/0x<transaction-hash>)
```

The TypeScript version and a 10-line minimal snippet are in [quickstart/](quickstart/).

## How x402 works

1. You call an endpoint without paying and get `402 Payment Required`, with the price, network and receiving address in the `PAYMENT-REQUIRED` header.
2. Your x402 client signs a USDC transfer for exactly that amount.
3. You retry with the signed payment. A facilitator settles it on Base, and you get `200` with the data and the transaction hash.

The official x402 client libraries ([Python](https://pypi.org/project/x402/), [TypeScript](https://www.npmjs.com/package/@x402/fetch)) do steps 2 and 3 for you.

## Security

- **Use a dedicated wallet with a few dollars of USDC on Base mainnet. Never your main wallet.** The facilitator pays the gas, so the wallet only needs USDC.
- **Dry run by default.** Every example shows what it would pay and stops. It only pays with `--pay` or `X402_PAY=1`.
- **`--pay` spends real USDC on Base mainnet.** There is no testnet endpoint. The repository's tests run against a local fake API and a fake Base RPC, never real money.
- **Never more than the advertised price.** Each call pays at most the endpoint's advertised price (fixed in the code, [docs/endpoints.md](docs/endpoints.md)), and every example refuses to spend more than `MAX_SPEND_USD` per run (default $0.10) and prints what the run cost.
- **Only SwapHunt is paid.** A fixed payTo allowlist holds SwapHunt's own address; any other `payTo` is refused before signing, and an empty allowlist pays no one. Only exact USDC on Base is signed, never an `upfront` payment flow. The MCP server's list can be replaced with `PAYTO_ALLOWLIST` (see [mcp-server](mcp-server/README.md#settings)).
- **Never twice for one call.** Every signed payment is journaled (`.x402-pending.json`, or `X402_PENDING_FILE`) until the API confirms it. If the outcome is unknown (timeout, lost response), no new payment is signed until it is reconciled: after the authorization expires, the USDC contract on Base says whether it was used (`BASE_RPC_URL`, read-only). The rules live in `x402_guard.py`, one identical copy per example folder.
- **Locked dependencies.** Signing runs in the same process as your key, so every Python dependency, transitive ones included, is pinned with sha256 hashes in `requirements.txt` and installed with `pip install --require-hashes`: pip refuses a package that differs from the one that was locked. Change `requirements.in` and run `scripts/lock_deps.sh` (needs [uv](https://docs.astral.sh/uv/)). The TypeScript quickstart is locked by `package-lock.json`.
- **Never commit keys.** Put `PRIVATE_KEY` and API keys in `.env` (ignored by git), using [.env.example](.env.example) as the template.

## Links

- SwapHunt: [swaphunt.dev](https://swaphunt.dev)
- API base URL: `https://x402.swaphunt.dev` (OpenAPI docs at [/docs](https://x402.swaphunt.dev/docs))
- x402 protocol: [x402.org](https://x402.org)

## License

[MIT](LICENSE)

Nothing here is investment advice.
