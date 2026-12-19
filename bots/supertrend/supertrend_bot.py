"""Supertrend alert bot — ALERTS ONLY (places no orders, needs no Bitunix API key).

System (LOCKED Nov 26 2026, same rules as the forward log): Trend Indicator A (v2.3) Open line = EMA 200 of the Heikin Ashi
open; Supertrend (KivancOzbilgic logic) on that line, ATR 10 (Wilder), multiplier 1; 4h candles. Always in: a BUY flips
long, a SELL flips short. Signal on a 4h close, act at the next 4h open. Size shown: $10 risk to the Supertrend line,
position capped at $1,000.

Data: Bitunix public futures candles (no key). The forward log uses Binance spot candles, so a flip can very rarely land one
candle apart between the two.

Each run:
  1. pulls the last ~1,500 closed 4h candles for each coin and computes the Supertrend;
  2. compares every candle closed since the last run with state.json and sends a phone alert (ntfy) for each flip;
  3. appends one heartbeat row per coin to log.csv (also when nothing changed), so a missed run shows up;
  4. sends a short daily status once the 16:00 UTC close is checked (even if that run is late), and an alert on any error or stale data.
Usage: python supertrend_bot.py            (env NTFY_TOPIC must be set to send alerts; DRY_RUN=1 prints instead)
"""
import os, sys, json, time, csv, datetime as dt, urllib.request, urllib.parse
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
STATE, LOG = os.path.join(HERE, "state.json"), os.path.join(HERE, "log.csv")
COINS = ["BTCUSDT", "ETHUSDT"]
N_EMA, ATR_N, MULT = 200, 10, 1.0
RISK, CAP = 10.0, 1000.0
BARS = 1500
H4 = 4 * 3600 * 1000
KLINE = "https://fapi.bitunix.com/api/v1/futures/market/kline"
DRY = os.environ.get("DRY_RUN") == "1"
TOPIC = os.environ.get("NTFY_TOPIC", "")


# ---------------- alerts ----------------
def notify(title, body, priority="default", tags=""):
    if DRY or not TOPIC:
        print(f"[ALERT] {title}\n{body}\n"); return
    req = urllib.request.Request(f"https://ntfy.sh/{TOPIC}", data=body.encode(), method="POST",
                                 headers={"Title": title, "Priority": priority, "Tags": tags})
    for k in range(3):
        try: urllib.request.urlopen(req, timeout=20); return
        except Exception: time.sleep(2 + 2 * k)


# ---------------- data ----------------
def get_json(url):
    last = None
    for k in range(4):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "trade-alert-bot"}), timeout=20)
            j = json.load(r)
            if str(j.get("code", 0)) != "0": raise RuntimeError(f"Bitunix error {j.get('code')}: {j.get('msg')}")
            return j["data"]
        except Exception as e:
            last = e; time.sleep(1 + 2 * k)
    raise RuntimeError(f"Bitunix request failed: {last}")


def candles(sym, now_ms):
    """Closed 4h candles, oldest first: arrays t (open ms), o, h, l, c."""
    rows, end = {}, None
    while len(rows) < BARS:
        q = {"symbol": sym, "interval": "4h", "limit": 200}
        if end: q["endTime"] = end
        d = get_json(f"{KLINE}?{urllib.parse.urlencode(q)}")
        if not d: break
        for r in d: rows[int(r["time"])] = r
        mn = min(int(r["time"]) for r in d)
        if len(d) < 2: break
        end = mn - 1; time.sleep(0.2)
    t = np.array(sorted(rows)); t = t[t + H4 <= now_ms]                     # closed candles only
    f = lambda k: np.array([float(rows[x][k]) for x in t])
    return t, f("open"), f("high"), f("low"), f("close")


# ---------------- system (copied from st_trendA_open.py, frozen) ----------------
def ema(x, p):
    r = np.full(len(x), np.nan); a = 2 / (p + 1); r[p - 1] = x[:p].mean()
    for i in range(p, len(x)): r[i] = a * x[i] + (1 - a) * r[i - 1]
    return r


def rma(x, p):
    r = np.full(len(x), np.nan); r[p - 1] = x[:p].mean()
    for i in range(p, len(x)): r[i] = (x[i] + (p - 1) * r[i - 1]) / p
    return r


def supertrend_ta_open(o, h, l, c):
    hc = (o + h + l + c) / 4
    ho = np.empty(len(c)); ho[0] = (o[0] + c[0]) / 2
    for i in range(1, len(c)): ho[i] = (ho[i - 1] + hc[i - 1]) / 2
    src = ema(ho, N_EMA)
    n = len(c); pc = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.c_[h - l, np.abs(h - pc), np.abs(l - pc)], axis=1)
    atr = rma(tr, ATR_N)
    up = np.full(n, np.nan); dn = np.full(n, np.nan); trend = np.ones(n, int)
    for i in range(n):
        if np.isnan(src[i]) or np.isnan(atr[i]): continue
        u = src[i] - MULT * atr[i]; d = src[i] + MULT * atr[i]
        u1 = up[i - 1] if i and not np.isnan(up[i - 1]) else u
        d1 = dn[i - 1] if i and not np.isnan(dn[i - 1]) else d
        up[i] = max(u, u1) if c[i - 1] > u1 else u
        dn[i] = min(d, d1) if c[i - 1] < d1 else d
        t = trend[i - 1] if i else 1
        trend[i] = 1 if (t == -1 and c[i] > d1) else (-1 if (t == 1 and c[i] < u1) else t)
    line = np.where(trend == 1, up, dn)
    return src, line, trend


# ---------------- helpers ----------------
def utc(ms): return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)


def pt(ms):
    try:
        from zoneinfo import ZoneInfo
        return utc(ms).astimezone(ZoneInfo("America/Los_Angeles")).strftime("%a %b %d %-I:%M %p PT")
    except Exception:
        return utc(ms).strftime("%Y-%m-%d %H:%M UTC")


def size_for(close, line):
    dist = abs(close - line)
    if dist <= 0: return 0.0, 0.0
    notional = min(RISK / (dist / close), CAP)
    return notional, dist / close * 100


def fmt(x): return f"{x:,.2f}" if x < 1000 else f"{x:,.0f}"


def main():
    now_ms = int(time.time() * 1000)
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    new_log = not os.path.exists(LOG)
    logf = open(LOG, "a", newline=""); w = csv.writer(logf)
    if new_log:
        w.writerow(["run_utc", "coin", "bar_close_utc", "close", "ta_open", "st_line", "trend", "flip", "alert", "note"])
    run_utc = utc(now_ms).strftime("%Y-%m-%d %H:%M")
    status = []
    send_status = os.environ.get("FORCE_STATUS") == "1"
    for sym in COINS:
        coin = sym.replace("USDT", "")
        t, o, h, l, c = candles(sym, now_ms)
        if len(t) < 600: raise RuntimeError(f"{coin}: only {len(t)} closed 4h candles from Bitunix")
        src, line, trend = supertrend_ta_open(o, h, l, c)
        last_close_ms = int(t[-1]) + H4
        if now_ms - last_close_ms > 9 * 3600 * 1000:
            notify(f"Supertrend bot: stale {coin} data", f"Newest closed 4h candle from Bitunix is {pt(last_close_ms)}. Check the chart by hand.", "high", "warning")
        st = state.get(coin)
        first_run = st is None
        start_i = len(t) - 1 if first_run else int(np.searchsorted(t, st["last_bar_open_ms"], side="right"))
        if not first_run and start_i < len(t) - 1:
            note_missed = f"{len(t) - 1 - start_i} earlier candle(s) checked late"
        else:
            note_missed = ""
        prev_trend = int(trend[start_i - 1]) if start_i >= 1 else int(trend[start_i])
        if not first_run and int(st["trend"]) != prev_trend:
            # stored state disagrees with the recomputed history (history shift at the warm-up edge): report, trust the recompute
            notify(f"Supertrend bot: {coin} state check", f"Saved side {('LONG' if st['trend'] == 1 else 'SHORT')} differs from recomputed side "
                   f"{('LONG' if prev_trend == 1 else 'SHORT')} before {pt(int(t[start_i]) + H4)}. Using the recomputed side.", "high", "warning")
        for i in range(max(start_i, 1), len(t)):
            if not first_run and utc(int(t[i]) + H4).hour == 16:
                send_status = True          # daily status once per day: on the first run that sees the 16:00 UTC close
            flip = int(trend[i]) != int(trend[i - 1])
            alert = ""
            if flip and not first_run:
                side = "LONG" if trend[i] == 1 else "SHORT"; verb = "BUY" if trend[i] == 1 else "SELL"
                notional, pct = size_for(c[i], line[i])
                late = (now_ms - (int(t[i]) + H4)) / 3600000
                body = (f"{coin} 4h close {pt(int(t[i]) + H4)}: {verb} -> flip to {side}.\n"
                        f"Close {fmt(c[i])}, Supertrend line {fmt(line[i])} ({pct:.2f}% away).\n"
                        f"$10 risk size: ${notional:,.0f} position (cap $1,000). Close the old side, open {side} at the next open.\n"
                        f"Alerts only: no order was placed." + (f"\nNote: sent {late:.1f} h after the close." if late > 1.5 else ""))
                notify(f"{coin} Supertrend {verb} ({side})", body, "high", "chart_with_upwards_trend" if trend[i] == 1 else "chart_with_downwards_trend")
                alert = verb
            w.writerow([run_utc, coin, utc(int(t[i]) + H4).strftime("%Y-%m-%d %H:%M"), c[i], round(src[i], 4), round(line[i], 4),
                        int(trend[i]), int(flip), alert, note_missed if i == start_i else ("first run" if first_run else "")])
        # side and age of current position
        j = len(trend) - 1
        while j > 0 and trend[j - 1] == trend[-1]: j -= 1
        state[coin] = dict(last_bar_open_ms=int(t[-1]), trend=int(trend[-1]), line=float(line[-1]), close=float(c[-1]),
                           since_close_utc=utc(int(t[j]) + H4).strftime("%Y-%m-%d %H:%M"), updated_utc=run_utc)
        status.append(f"{coin}: {'LONG' if trend[-1] == 1 else 'SHORT'} since {pt(int(t[j]) + H4)}; close {fmt(c[-1])}, line {fmt(line[-1])}")
        if first_run:
            notify(f"Supertrend bot started: {coin}", f"{status[-1]}.\nAlerts will come on each new flip.", "default", "robot")
    logf.close()
    json.dump(state, open(STATE, "w"), indent=1)
    if send_status:
        notify("Supertrend daily status", "\n".join(status) + "\nAlerts only: no orders placed.", "low", "white_check_mark")
    print("\n".join(status))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        notify("Supertrend bot ERROR", f"{type(e).__name__}: {e}\nThe bot did not finish this run. Check the chart by hand.", "urgent", "rotating_light")
        raise
