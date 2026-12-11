#!/usr/bin/env python3
"""Longtail Scout — 24h SCOUT re-check (settlement tracking).

Re-fetches the price of every pool the scout flagged SCOUT, 24 hours after
it was scouted, and records the return since scouting. No number is
invented: the scouted price comes from data/ledger.json, the current price
from a live CoinGecko Pro API pool lookup through the same connector helper
the scout uses (coingecko_api.py), so the API key never appears here.

How it works:
  1. Read data/ledger.json (latest scan). Register every SCOUT receipt not
     already tracked, with its scouted price and scout time (checked_at).
  2. For each tracked pool still pending whose scout time is at least 24h
     ago, fetch its current price from
     /onchain/networks/solana/pools/{pool_address} and record the return.
  3. Results live in data/settlement.json (machine-readable) and a one-line
     human-readable entry is appended to the re-check log in the goal's
     hidden_files/ (path passed with --log, default
     ~/workspace/goals/coingecko-long-tail-solana-hackathon/hidden_files/recheck-log.txt).

Idempotent: re-running the same day registers nothing new and settles
nothing twice — a pool is settled once, then its status flips to settled.
A pool whose lookup fails transiently (API flake) stays pending and is
retried the next day; a pool CoinGecko no longer returns (HTTP 404) is
recorded once as unavailable with no return, not retried.

Known limitation: data/ledger.json holds only the latest scan — the 6-hourly
refresh overwrites it. A SCOUT that appears in one scan and drops out of
the next before a re-check run sees it is never registered. In practice
SCOUTs persist across scans (they come from the new+trending lists), but a
fast-vanishing pool can be missed; that gap is recorded, not hidden.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
LEDGER_PATH = os.path.join(DATA, "ledger.json")
SETTLEMENT_PATH = os.path.join(DATA, "settlement.json")
DEFAULT_LOG = os.path.expanduser(
    "~/workspace/goals/coingecko-long-tail-solana-hackathon/"
    "hidden_files/recheck-log.txt")
# Same helper resolution as scout.py: COINGECKO_HELPER env var wins; else the
# repo-local client (needs COINGECKO_PRO_API_KEY); else the author's
# connector helper on this machine (credential store, no key in env).
HELPER = os.environ.get(
    "COINGECKO_HELPER",
    os.path.join(ROOT, "agent", "coingecko_api.py")
    if os.environ.get("COINGECKO_PRO_API_KEY") else os.path.expanduser(
        "~/workspace/custom-connectors/custom.coingecko/bin/coingecko_api.py"))

MIN_AGE_HOURS = 24


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def cg_get_pool_price(pool_address):
    """Current USD price of one pool via the connector helper.

    Returns (price, error_kind): price is a float or None; error_kind is
    None on success, "not_found" on HTTP 404 (pool gone), "transient"
    on any other failure (egress flake, 429, timeout) after 3 attempts.
    """
    cmd = ["python3", HELPER, "get",
           f"/onchain/networks/solana/pools/{pool_address}"]
    saw_404 = False
    for attempt in range(3):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if out.returncode == 0 and out.stdout.strip():
                data = json.loads(out.stdout)
                price = data.get("data", {}).get("attributes", {}).get(
                    "base_token_price_usd")
                try:
                    return float(price), None
                except (TypeError, ValueError):
                    return None, "transient"
            err = (out.stderr or out.stdout)[:300]
            if "404" in err:
                saw_404 = True
            print(f"  pool {pool_address} attempt {attempt + 1} failed: {err}",
                  flush=True)
        except Exception as e:  # noqa: BLE001 - network flake, retry
            print(f"  pool {pool_address} attempt {attempt + 1} exception: {e}",
                  flush=True)
        time.sleep(2 * (attempt + 1))
    return None, ("not_found" if saw_404 else "transient")


def load_settlement():
    if os.path.exists(SETTLEMENT_PATH):
        with open(SETTLEMENT_PATH) as f:
            return json.load(f)
    return {"agent": "Longtail Scout 24h re-check",
            "updated_at": None,
            "tracked": [],
            "settlements": []}


def main():
    log_path = sys.argv[sys.argv.index("--log") + 1] if "--log" in sys.argv \
        else DEFAULT_LOG
    started = now_iso()
    print(f"[{started}] Longtail Scout 24h re-check starting", flush=True)

    if not os.path.exists(LEDGER_PATH):
        print(f"ERROR: ledger not found: {LEDGER_PATH}", flush=True)
        return 1
    with open(LEDGER_PATH) as f:
        ledger = json.load(f)
    run_finished = ledger.get("run_finished_at")
    receipts = ledger.get("receipts_list", [])
    scouts = [r for r in receipts if r.get("verdict") == "SCOUT"]
    print(f"Latest scan {run_finished}: {len(scouts)} SCOUT in ledger",
          flush=True)

    settlement = load_settlement()
    tracked = {t["pool_address"]: t for t in settlement["tracked"]}
    registered = 0
    for r in scouts:
        addr = r.get("pool_address")
        price = r.get("price_usd")
        scouted_at = r.get("checked_at")
        if not addr or addr in tracked:
            continue
        if price is None or parse_iso(scouted_at) is None:
            print(f"  skip {addr}: no scouted price/time in receipt", flush=True)
            continue
        tracked[addr] = {
            "pool_address": addr,
            "pool_name": r.get("pool_name"),
            "base_mint": r.get("base_mint"),
            "scouted_price_usd": price,
            "scouted_at": scouted_at,
            "run_finished_at": run_finished,
            "status": "pending",
        }
        registered += 1
    print(f"Registered {registered} new SCOUT(s) to track", flush=True)

    now = datetime.now(timezone.utc)
    settled_now = []
    still_pending = 0
    failed_transient = []
    for addr, t in tracked.items():
        if t["status"] != "pending":
            continue
        scouted_dt = parse_iso(t["scouted_at"])
        age_h = (now - scouted_dt).total_seconds() / 3600
        if age_h < MIN_AGE_HOURS:
            still_pending += 1
            continue
        price_now, err = cg_get_pool_price(addr)
        if err == "not_found":
            entry = {"pool_address": addr,
                     "pool_name": t["pool_name"],
                     "scouted_at": t["scouted_at"],
                     "rechecked_at": now_iso(),
                     "scouted_price_usd": t["scouted_price_usd"],
                     "price_usd_now": None,
                     "return_pct": None,
                     "note": "pool no longer returned by CoinGecko (404)"}
            settlement["settlements"].append(entry)
            t["status"] = "unavailable"
            settled_now.append(entry)
            print(f"  {t['pool_name']} ({addr}): pool gone (404)", flush=True)
        elif err is not None or price_now is None:
            failed_transient.append(addr)
            print(f"  {t['pool_name']} ({addr}): price fetch failed, "
                  f"stays pending for tomorrow", flush=True)
        else:
            ret = ((price_now - t["scouted_price_usd"])
                   / t["scouted_price_usd"] * 100) if t["scouted_price_usd"] else None
            entry = {"pool_address": addr,
                     "pool_name": t["pool_name"],
                     "scouted_at": t["scouted_at"],
                     "rechecked_at": now_iso(),
                     "scouted_price_usd": t["scouted_price_usd"],
                     "price_usd_now": price_now,
                     "return_pct": round(ret, 2) if ret is not None else None,
                     "note": None}
            settlement["settlements"].append(entry)
            t["status"] = "settled"
            settled_now.append(entry)
            print(f"  {t['pool_name']}: {t['scouted_price_usd']} -> "
                  f"{price_now} ({entry['return_pct']}%)", flush=True)

    settlement["tracked"] = list(tracked.values())
    settlement["updated_at"] = now_iso()
    with open(SETTLEMENT_PATH, "w") as f:
        json.dump(settlement, f, indent=2)

    # Human-readable log line.
    settled_txt = "; ".join(
        f"{e['pool_name']} {e['return_pct']}%" if e["return_pct"] is not None
        else f"{e['pool_name']} unavailable"
        for e in settled_now) or "none"
    line = (f"{started} | registered {registered} | settled {len(settled_now)} "
            f"({settled_txt}) | pending<24h {still_pending} | "
            f"fetch-failed {len(failed_transient)}")
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, "a") as f:
            f.write(line + "\n")
    except OSError as e:
        print(f"  WARNING: could not write log {log_path}: {e}", flush=True)

    print(f"[{now_iso()}] done: registered {registered}, "
          f"settled {len(settled_now)}, pending<24h {still_pending}, "
          f"fetch-failed {len(failed_transient)} — wrote {SETTLEMENT_PATH}",
          flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
