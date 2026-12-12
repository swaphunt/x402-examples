# Changelog

## 0.9.3 (2026-12-12)

- Changed: the price in each tool description (`prices.json`) is a hard limit. A 402 above it is refused before signing, with the new and the listed price and a note that swaphunt-mcp needs an update; a lower live price is paid. The API's price list can only lower the limit.
- Fixed: a call whose earlier payment turned out to be settled (paid, response lost) is not paid again while the server runs, and the error no longer suggests running it again.
- Fixed: a 402 with `maxTimeoutSeconds` outside 1 to 300 seconds, or a transfer method other than EIP-3009, is refused before signing.
- Fixed: `MAX_SPEND_USD` must be a finite number of USD, 0 or more (`nan`, `inf` and negative values stop the server at start).
- Fixed: `PRIVATE_KEY_FILE` is read only when `X402_PAY=1`, stays out of the process environment, and is refused if other users can read it (or if `PRIVATE_KEY` is set as well).
- Fixed: the payment journal is written to disk (fsync) before it replaces the old one, is locked on Windows too, and a reservation is never dropped while the process that made it is running.
- Changed: the payment stack (eth-account, web3, httpx and the packages that handle the key) is pinned to the tested versions, not only the direct dependencies. pmfees 0.5.0 (was 0.3.1): Kalshi accepts fractional contracts in steps of 0.01.

## 0.9.2 (2026-12-10)

- Fixed: 9 of 30 tool descriptions showed the prices from SwapHunt's price test, which ended on 2026-12-09, not the live prices: `get_fear_greed`, `get_price`, `get_trading_session` and `get_weekend_liquidity` $0.001 (were $0.005), `get_market_regime` and `get_volatility` $0.002 (were $0.010), `get_funding_rates`, `get_coin_strength` and `get_momentum_rank` $0.003 (were $0.015). Payments were not affected: the limit comes from the API's live price list.
- Changed: the built-in prices live in one file, `prices.json`, written by `scripts/snapshot_402.py` from the live 402s together with the test fixture. Tool descriptions and the fallback limit both read it, so they can no longer disagree.
- Changed: `get_price` and `get_prices` no longer say which one costs less (it stopped being true); a test rejects price comparisons in descriptions.
- Changed: `--check` also compares each description with the live price list, not only the live 402.
- Added: `tests/test_live_prices.py` fails when a description differs from the live 402 or the live price list (CI job `live-prices`, on every PR and weekly).

## 0.9.1 (2026-12-04)

- Changed: the server instructions say that `pm_fees` and `get_spending` are free and local, and that without `X402_PAY=1` every paid tool is a dry run that pays nothing. Before, they said every tool except `get_spending` costs USDC.
- Added: every tool parameter has a description in the input schema (e.g. `symbol`, `price_type`, `period`, `level`), so agents no longer see bare names.
- Changed: `pm_fees` says that `contracts` is a number of contracts, and only a USD amount is converted with USD / price.
- Changed: clearer descriptions: `get_market_regime` says BTC only up front, `is_this_support` says it does not assess resistance, `get_expected_move` no longer mentions stops, and `get_price` points to `get_prices`, which costs less also for one coin.
- Docs: Cursor setup, Base-only payment note and an MCP section at the top of the repo README (Glama shows that README).

## 0.9.0 (2026-12-01)

- Changed: only SwapHunt's own address (`0xD6b585DD2F48263D08FB75EA28c1598d845d23a8`) is paid by default. `PAYTO_ALLOWLIST` replaces that list; set but empty, nothing is paid. Before, an unset `PAYTO_ALLOWLIST` allowed any `payTo` the API quoted.
- Added: no double payment. Every signed payment is journaled (`X402_PENDING_FILE`) until the API confirms it. A payment with an unknown outcome (timeout, lost response) blocks new payments, also across restarts, until it has expired on Base and the USDC contract says whether it was used (`BASE_RPC_URL`, read-only). The retry of a call that turns out to be paid pays nothing. Two identical calls at the same time pay once.
- Added: the `payment-identifier` extension is sent when the API declares it, with the same id across attempts at the same call.
- Changed: a 402 with `paymentFlow` `upfront` or `escrow` is refused (they settle before the data is sent); x402 v1 requirements are never signed; the client registers Base only, not every EVM network.
- A call that failed before anything was signed now says "Not paid" and no longer counts against the session cap.
- Errors about the Base RPC show only its scheme and host, never the path, query or user info of `BASE_RPC_URL`, where keyed RPC providers put their API key.
- Changed: x402 2.29.0 (was 2.28.0). Tested with all tests against a local fake API and fake Base RPC, without network access, and `swaphunt-mcp --check` against the live API (no payment). No real payment was made for this release.

## 0.8.3 (2026-11-22)

- Changed: `server.json` and the README say that `PRIVATE_KEY_FILE` and `PRIVATE_KEY` are optional and only needed to pay (with `X402_PAY=1`). Both were already `isRequired: false`; without a key the server starts and every tool is a dry run. No code change.

## 0.8.2 (2026-11-22)

- Added: `server.json` lists the hosted free trial as a remote (`streamable-http`, https://api.swaphunt.dev/mcp), so the MCP Registry shows the URL next to the PyPI package. The README has a "Hosted (free trial)" section.
- Changed: `get_spending` description follows "Use when the user asks … Returns … Ex: …" like the other tools. No change to its output.

## 0.8.1 (2026-11-20)

- Changed: x402 2.28.0 (was 2.26.0). No change to the tools or settings. Tested with all tests, a dry run against the live API and one real $0.001 payment (`get_supported_assets`, MAX_SPEND_USD=0.01, PAYTO_ALLOWLIST set) on 2026-11-20.
- Note: x402 2.28 logs one INFO line on stderr when it signs a payment (`EthAccountSigner.sign_typed_data: primaryType=TransferWithAuthorization …`). It holds no key or amount, and stderr is not part of the MCP channel.

## 0.8.0 (2026-11-20)

- Changed: pmfees 0.3.0 (was 0.1.1). `pm_fees` picks polymarket.com's rates by fill time: the old rates before 2026-11-20 23:59 UTC, the new ones from then (e.g. Crypto 0.07 -> 0.01, Tech 0.04 -> 0.05). New optional `at` argument (ISO 8601 fill time, default now; used for polymarket.com). Polymarket US rates as of 2026-11-15.
- Changed: every tool description follows "Use when the user asks … Returns … Ex: …" (at most ~300 characters before the price), the same text as the API's `/.well-known/x402`, with tool names instead of API paths.
- Changed: one name per argument. A coin is `symbol` (was `asset` on get_price, get_chop_detection, get_volatility, get_market_silence, get_compression_alert, get_expected_move, and `coin` on get_halving, get_coin_strength, get_correlation), several coins are `symbols` (was `assets` on get_prices), and a lookback is `period` (was `lookback` on get_market_silence). The `quote`/`currency` arguments are gone: only USDC exists.
- Changed: `get_correlation` documents 7d and 30d only (24h is rejected by the API before payment).
- Needs the API with the new names (live since 2026-11-20 08:18 UTC); the API still accepts the old names, so 0.7.0 keeps working.

## 0.7.0 (2026-11-12)

- Added: `pm_fees`, a free tool that runs locally. It gives the exact trading fee for one order on Kalshi, Polymarket US or polymarket.com: `fee_usd`, `fee_pct_of_trade_value`, the break-even exit price for a round trip, and the rates' `as_of` (plus Kalshi's fee schedule version). It is computed by [pmfees](https://github.com/swaphunt/pmfees) 0.1.1 (new dependency, pinned) from each platform's official fee schedule. No API call and no payment, and it does not count against `MAX_SPEND_USD`. Annotations: `readOnlyHint`, not destructive, closed world.
- Orders a platform would not accept return `{"error": "invalid_input"}` with pmfees' reason. Examples: fractional Kalshi contracts, Polymarket US sizes that are not a multiple of 0.01, polymarket.com without a category, a price outside 0-1, an unknown tier or multiplier.
- Tests: pmfees' README examples (Kalshi 0.33 × 7 = $0.1084, centicent rounding, multipliers and maker, Polymarket US tier 4, polymarket.com Crypto, break-even), the error messages, the annotations, and that the tool sends no request to the API.

## 0.6.0 (2026-11-11)

- Changed: the price a tool may pay is read from the API's own price list, `/.well-known/x402` on the same host, fetched on the first paid call and again after an hour. A price change on the API no longer needs a new release. A 402 that asks for more than the list says is still refused before anything is signed, in dry runs too. If the list cannot be fetched, the price built into the release is the limit (a list fetched earlier stays in use until a fetch succeeds).
- Added: a single call that costs more than `MAX_SPEND_USD` is refused before signing, in dry runs too.
- Changed: built-in prices follow SwapHunt's price test from 2026-11: `get_fear_greed`, `get_price`, `get_trading_session` and `get_weekend_liquidity` $0.005; `get_market_regime` and `get_volatility` $0.010; `get_funding_rates`, `get_coin_strength` and `get_momentum_rank` $0.015. Version 0.5.0 refuses these nine tools once the API charges the new prices; upgrade with `uvx swaphunt-mcp@latest`.
- Tests: the fake API serves `/.well-known/x402`; new tests for a price change in the list, a 402 above the list, an unavailable list (fallback), one fetch per session and the `MAX_SPEND_USD` limit.

## 0.5.0 (2026-11-09)

- Added: `PAYTO_ALLOWLIST`, a comma-separated list of addresses the server may pay. A quote to any other `payTo` is refused before anything is signed, in dry runs too. A malformed entry stops the server at start. Without it, any `payTo` can be paid (still capped by `MAX_SPEND_USD`), and the server says so on stderr when payments are on.
- Added: dry-run results include `pay_to`, the address the call would pay, so you can fill in `PAYTO_ALLOWLIST` from a dry run.
- Added: every request sends `User-Agent: swaphunt-mcp/<version>`.
- Changed: the price check (a tool refuses to pay more than the price in its description) and the session cap compare with a small tolerance, and a failed quote (network error, no 402) returns `Not paid: ...` instead of raising.
- Added: tests against a local fake API (`tests/`): a contract test of every tool against a snapshot of the live 402 responses (route, price, parameters, defaults), dry run, session cap, price check, payment lock, `PAYTO_ALLOWLIST`, `not_covered` and `--check`. `scripts/snapshot_402.py` refreshes the snapshot and pays nothing.
- `SWAPHUNT_API_URL` points the server at another base URL. It exists for the tests; leave it unset.

## 0.4.1 (2026-11-05)

- Changed: depends on `x402[httpx,evm]` 2.26.0 (was 2.25.0); built with hatchling 1.33.0. No tool or behaviour changes.
- Release: published to PyPI and the MCP registry from GitHub Actions (OIDC), no tokens.

## 0.4.0 (2026-11-03)

First release on PyPI and the MCP registry since 0.1.0. Versions 0.2.0 and 0.3.0 were never published; their changes are merged into this release.

The SwapHunt x402 API sells 30 endpoints, and the server has 30 paid tools plus `get_spending`. Everything coin-specific is computed from Hyperliquid perpetuals (USDC-margined); the rest is Fear & Greed, the halving countdown and trading-session context.

- Added (coin analysis and sanity checks, $0.003 each): `get_coin_strength`, `get_momentum_rank`, `get_correlation`, `is_this_a_dip`, `is_this_a_breakout`, `is_this_support`, `is_this_oversold`, `how_late_am_i`, `get_pump_age`, `is_price_extended`, `get_green_candle_streak`. They cover the top 50 Hyperliquid perpetuals by 30-day volume. For any other coin the API answers `422 not_covered` before asking for payment; the tool returns a clear message with the covered list, nothing is paid and nothing counts against the session cap.
- Added: `get_supported_assets` ($0.001), `get_market_silence` ($0.002), `get_compression_alert` ($0.003), `get_expected_move` ($0.003), `get_top_funding_rates` ($0.003), `get_funding_history` ($0.004), `get_fear_greed_compare` ($0.002), `get_fear_greed_history` ($0.005), `get_halving` ($0.001), `get_weekend_liquidity` ($0.001).
- Removed: `get_market_overview`, `get_liquidations`, `get_crypto_news`, `get_sentiment_summary`, `get_macro_events`. Their endpoints are no longer on the x402 API.
- Changed: tools follow the API's current parameters and defaults. Prices are quoted in USDC (`currency`/`quote` default `USDC`; `USD` and `USDT` are accepted as aliases), `get_price` and `get_prices` take `price_type` `mark` (default) or `mid`, `get_volatility` defaults to `period="7d"`, and `get_alt_season` takes no parameters.
- Funding is hourly: annualized rate = hourly rate x 8760. `get_funding_history` covers up to 365 days and reports `history_days` per coin.

## 0.3.0 and 0.2.0 (unreleased)

Never published. Merged into 0.4.0.

## 0.1.0 (2026-10-31)

First packaged release as `swaphunt-mcp` (not published to PyPI).
