# Supertrend alert bot (alerts only)

Sends a phone alert (ntfy) when the Supertrend on the Trend A 200 Open line flips on BTC or ETH 4h. It places no orders and needs no Bitunix API key.

Rules: the locked forward-log version (Nov 26 2026) — Trend A EMA 200 Open line, Supertrend ATR 10 (Wilder) ×1, 4h, always in.
Alert size: $10 risk to the Supertrend line, position capped at $1,000.

## What it does every 4 hours
- Runs 7 minutes after each 4h close (00, 04, 08, 12, 16, 20 UTC = 4 pm, 8 pm, midnight, 4 am, 8 am, noon Pacific in winter).
- Pulls the last 1,500 closed 4h candles from Bitunix's public API and computes the Supertrend.
- Alerts on every flip since the last run, so a missed or late run still reports what it missed, with how late it is.
- Writes one heartbeat row per coin to `log.csv` and saves the current side in `state.json`.
- Sends a status message once a day (16:00 UTC run = 8 am Pacific in winter, 9 am in summer).
- Sends an urgent alert if the run fails or Bitunix data is stale.

## Setup
1. The repo already has the `NTFY_TOPIC` secret (used by `test.yml`), so no new secret is needed.
2. Settings → Actions → General → Workflow permissions: allow read and write, so the run can save `state.json` and `log.csv`.
3. Actions tab → "Supertrend alerts (BTC, ETH 4h)" → Run workflow once. You should get a "bot started" message per coin and a status message.

The repo is public, so `log.csv` is public too; it only holds public prices and signals. When the bot starts trading, account data goes to a private log (Google Drive), never into this repo, and the API key goes only in GitHub secrets.

## Checked
- Same signals as the frozen `st_trendA_open.py` on the same candles (every candle and line value).
- Bitunix vs Binance spot flips, Jun 1 – Dec 11 2026: BTC 10/10 and ETH 2/2 at the same candle and side.
- Missed-run test: a state 331 candles old reported the one flip once, marked late; an immediate rerun sent no repeat.
