#!/usr/bin/env python3
"""Longtail Scout — 7-day lookback calibration.

Measures, on real CoinGecko data, whether the scout's momentum signal meant
anything a week ago. Method (documented so anyone can reproduce it):

  Universe: trending Solana pools (3 pages) — pools with price history.
  For each pool, pull 10 daily OHLCV candles (USD prices + volume).
  Signal as of ~7 days ago (the candle nearest 7 days back): that day's
  close/open >= +20% AND that day's volume >= $1,000.
  Outcome today: latest close >= the 7-days-ago close (price held or rose)
  AND current reserve >= $1,000 (still liquid).
  Report: n pools with full data, base hold rate (all pools), signal hold rate,
  median 7-day return of the signal group vs all pools.

No forward claim is made from this alone: it is a small-sample measurement
(n is shown beside every number), and the live forward ledger is the real test.
"""
import json
import os
import subprocess
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
# Same helper resolution as scout.py (see there).
HELPER = os.environ.get(
    "COINGECKO_HELPER",
    os.path.join(ROOT, "agent", "coingecko_api.py")
    if os.environ.get("COINGECKO_PRO_API_KEY") else os.path.expanduser(
        "~/workspace/custom-connectors/custom.coingecko/bin/coingecko_api.py"))


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cg_get(path, query=""):
    cmd = ["python3", HELPER, "get", path]
    if query:
        cmd.append(query)
    for attempt in range(3):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if out.returncode == 0 and out.stdout.strip():
                return json.loads(out.stdout)
            print(f"  cg {path} attempt {attempt + 1} failed", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"  cg {path} attempt {attempt + 1} exception: {e}", flush=True)
        time.sleep(2 * (attempt + 1))
    return None


def median(vals):
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def main():
    os.makedirs(DATA, exist_ok=True)
    started = now_iso()
    print(f"[{started}] calibration lookback starting", flush=True)

    pools = {}
    for page in (1, 2, 3):
        data = cg_get("/onchain/networks/solana/trending_pools", f"page={page}")
        for pool in (data.get("data", []) if data else []):
            addr = pool.get("attributes", {}).get("address")
            if addr:
                pools[addr] = pool
    print(f"Trending pools (3 pages): {len(pools)}", flush=True)

    target_ts = time.time() - 7 * 86400
    rows = []
    spans = []
    for pool in pools.values():
        a = pool["attributes"]
        addr = a.get("address")
        name = a.get("name")
        reserve = None
        try:
            reserve = float(a.get("reserve_in_usd")) if a.get("reserve_in_usd") else None
        except (TypeError, ValueError):
            reserve = None
        ohlcv = cg_get(f"/onchain/networks/solana/pools/{addr}/ohlcv/day",
                       "aggregate=1&limit=10")
        try:
            candles = ohlcv["data"]["attributes"]["ohlcv_list"]
        except (KeyError, TypeError):
            print(f"  {addr}: no candles", flush=True)
            continue
        if not candles or len(candles) < 7:
            print(f"  {addr}: only {len(candles) if candles else 0} candles", flush=True)
            continue
        candles = sorted(candles, key=lambda c: c[0])
        # Candle nearest 7 days ago (within a day), and the latest candle.
        c_old = min(candles, key=lambda c: abs(c[0] - target_ts))
        if abs(c_old[0] - target_ts) > 90000:
            print(f"  {addr}: no candle near 7d ago", flush=True)
            continue
        c_new = candles[-1]
        span_days = (c_new[0] - c_old[0]) / 86400
        spans.append(span_days)
        open_7d, close_7d, vol_7d = c_old[1], c_old[4], c_old[5]
        close_now = c_new[4]
        if not open_7d or not close_7d or not close_now:
            continue
        day_change = close_7d / open_7d - 1
        span_return = close_now / close_7d - 1
        signal = day_change >= 0.20 and vol_7d >= 1000
        held = span_return >= 0 and (reserve or 0) >= 1000
        rows.append({
            "pool_address": addr,
            "pool_name": name,
            "day_7d_ago_change_pct": round(day_change * 100, 1),
            "day_7d_ago_volume_usd": round(vol_7d, 2),
            "span_days": round(span_days, 1),
            "span_return_pct": round(span_return * 100, 1),
            "reserve_usd_now": reserve,
            "signal": signal,
            "held": held,
        })
        time.sleep(0.15)  # stay well under rate limits

    n = len(rows)
    sig = [r for r in rows if r["signal"]]
    base_held = sum(1 for r in rows if r["held"]) / n if n else None
    sig_held = sum(1 for r in sig if r["held"]) / len(sig) if sig else None
    result = {
        "measured_at": now_iso(),
        "method": ("Trending Solana pools (3 pages). Per pool, 10 daily OHLCV "
                   "candles; signal candle = the one nearest 7 days ago: that day "
                   "close/open >= +20% AND volume >= $1,000. Outcome: latest close "
                   ">= that candle's close AND reserve >= $1,000 now. Median span "
                   "between signal and latest candle is reported; small n is shown, "
                   "not hidden."),
        "n_pools": n,
        "n_signal": len(sig),
        "median_span_days": round(median(spans), 1) if spans else None,
        "base_hold_rate": round(base_held, 3) if base_held is not None else None,
        "signal_hold_rate": round(sig_held, 3) if sig_held is not None else None,
        "median_span_return_all_pct": (round(median([r["span_return_pct"] for r in rows]), 1)
                                       if rows else None),
        "median_span_return_signal_pct": (round(median([r["span_return_pct"] for r in sig]), 1)
                                          if sig else None),
        "rows": rows,
    }
    path = os.path.join(DATA, "calibration.json")
    with open(path, "w") as f:
        json.dump(result, f, indent=2)
    print(f"[{now_iso()}] lookback done: n={n} signal={len(sig)} "
          f"base_hold={result['base_hold_rate']} signal_hold={result['signal_hold_rate']}"
          f" — wrote {path}", flush=True)


if __name__ == "__main__":
    main()
