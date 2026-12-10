# Alert bot

Checks one price at a fixed interval, paying $0.001 per check with x402, and sends you a Telegram message when it crosses your threshold. One endpoint, one threshold, one channel.

| | |
|---|---|
| Endpoint | `/v1/tools/price` ($0.001 per check) |
| Threshold | `ALERT_BELOW` or `ALERT_ABOVE` (set exactly one) |
| Delivery | Telegram |
| Cost | $0.001 per check: $0.096/day and $2.88/month at 15 minutes; $0.024/day and $0.72/month at 60 minutes |

It alerts once when the price crosses the threshold, and again only after the price has gone back and crossed again. The last state is kept in a small file (`.alert-state.json` next to the script, or `ALERT_STATE_FILE`), so this also works when cron starts a new process for every check. Changing the asset or threshold starts fresh. If Telegram delivery fails, the next check tries again.

Tested end to end on 31 October 2026: paid checks on Base mainnet, a real Telegram message on the first crossing, and no message on the next `--once` run.

## Setup

Use a dedicated wallet with a few dollars of USDC on Base mainnet. Never your main wallet.

1. Create a Telegram bot with [@BotFather](https://t.me/BotFather) and copy its token.
2. Send your bot a message, then open `https://api.telegram.org/bot<token>/getUpdates` and copy `chat.id`.
3. Install and configure:

```bash
cd alert-bot
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.txt
cp ../.env.example ../.env    # fill in PRIVATE_KEY, TELEGRAM_*, ALERT_*
```

## Run

```bash
set -a; . ../.env; set +a
.venv/bin/python alert.py                 # dry run: shows price per check and cost per day
.venv/bin/python alert.py --pay           # polls every ALERT_INTERVAL_MIN minutes
.venv/bin/python alert.py --pay --once    # one check, then exit (for cron)
```

## Settings

| Variable | Default | |
|---|---|---|
| `ALERT_ASSET` | `BTC` | Any Hyperliquid perp symbol `/v1/tools/price` supports |
| `ALERT_BELOW` / `ALERT_ABOVE` | | Price level in USDC (Hyperliquid mark price); set exactly one |
| `ALERT_INTERVAL_MIN` | `15` | Minutes between checks |
| `MAX_SPEND_USD` | `0.10` | Cap per run; the bot stops before exceeding it (about 100 checks) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | | Where alerts go |
| `ALERT_STATE_FILE` | `.alert-state.json` next to `alert.py` | Remembers whether the last check was already past the threshold |

Running continuously at 15 minutes, the default cap of $0.10 lasts about 25 hours (100 checks). Raise `MAX_SPEND_USD` for longer runs, or use cron with `--once`, where each run is capped on its own.

Each check pays at most the advertised $0.001, only to SwapHunt's own address and only in USDC on Base (`x402_guard.py`). If a check's payment outcome is unknown (timeout, lost response), `--once` exits with status 1 and no new check is paid until the outcome is known: once the authorization has expired (at most a few minutes), the next check asks the USDC contract on Base whether it was used (`BASE_RPC_URL`, default `https://mainnet.base.org`, read-only) and then goes on. The journal is `.x402-pending.json` next to `alert.py` (or `X402_PENDING_FILE`).

## Expected output

Dry run:

```
Alert: BTC below $75,000, checked every 15 min via https://x402.swaphunt.dev/v1/tools/price
Price per check: $0.001 USDC on eip155:8453, payTo 0x<swaphunt-address>
Expected cost: $0.096 per day (96 checks), cap MAX_SPEND_USD=0.1 per run (about 100 checks)
Dry run: nothing paid. Re-run with --pay to start polling.
```

Paid check that triggers an alert:

```
2026-10-31 15:38  BTC $77,490.26  paid $0.001  run total $0.001  ALERT
This run cost $0.001.
```

The Telegram message reads: *BTC is $77,490.26, above your alert level $1,000.00. (SwapHunt x402 price check, not investment advice)*

## Cron

One check every 15 minutes, each run capped by `MAX_SPEND_USD`:

```cron
*/15 * * * * cd /path/to/x402-examples/alert-bot && set -a && . ../.env && set +a && PYTHONUNBUFFERED=1 .venv/bin/python alert.py --pay --once >> alert.log 2>&1
```

Each run reads and updates the state file, so you get one message per crossing, not one per check.

Nothing here is investment advice.
