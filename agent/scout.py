#!/usr/bin/env python3
"""Longtail Scout — agent run.

Scans the Solana long tail through the CoinGecko Pro API (onchain endpoints),
verifies each candidate against Solana mainnet state via the public RPC, and
issues a verdict with a full evidence receipt. No number is invented: every
figure in the ledger comes from a live API response, and anything that could
not be verified is recorded as unverified, never filled in.

CoinGecko access goes through the connector helper (coingecko_api.py), so the
API key never appears in this code, in arguments, or in logs.

Scoring rules (published in the README; change them there first, then here):
  FACTOR A — traction: reserve_usd >= 5_000 AND volume_h24 >= 1_000
              AND unique_traders_h24 >= 20 AND price_change_h24 >= -30%
              (no post-mortems: a token down more than 30% in a day is
              exit volume, not traction; it can only reach WATCH)
  FACTOR B — safety:  mint authority revoked AND freeze authority revoked
              AND pool age >= 1h AND fdv_usd <= 50_000_000
              AND reserve_usd / fdv_usd >= 0.05 (when fdv is known)
  Hard fail: mint authority live OR freeze authority live -> PASS, always.
  RPC unverified (mint check failed after retries) -> verdict capped at WATCH.
  SCOUT = A and B pass. WATCH = exactly one passes. PASS = neither / hard fail.
"""
import json
import os
import subprocess
import time
import sys
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "agent"))
import trader  # noqa: E402
DATA = os.path.join(ROOT, "data")
# CoinGecko helper resolution: COINGECKO_HELPER env var wins; else the
# repo-local client (needs COINGECKO_PRO_API_KEY); else the author's
# connector helper on this machine (credential store, no key in env).
HELPER = os.environ.get(
    "COINGECKO_HELPER",
    os.path.join(ROOT, "agent", "coingecko_api.py")
    if os.environ.get("COINGECKO_PRO_API_KEY") else os.path.expanduser(
        "~/workspace/custom-connectors/custom.coingecko/bin/coingecko_api.py"))
RPC_URL = os.environ.get("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")

# --- scoring thresholds (mirror README) ---
MIN_RESERVE_USD = 5_000
MIN_VOLUME_H24_USD = 1_000
MIN_TRADERS_H24 = 20
MIN_CHG_H24_PCT = -30  # freefall line: worse than -30% in 24h is not traction
MIN_POOL_AGE_HOURS = 1
MAX_FDV_USD = 50_000_000
MIN_RESERVE_TO_FDV = 0.05


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cg_get(path, query=""):
    """One read through the connector helper. Returns parsed JSON or None."""
    cmd = ["python3", HELPER, "get", path]
    if query:
        cmd.append(query)
    for attempt in range(3):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if out.returncode == 0 and out.stdout.strip():
                return json.loads(out.stdout)
            err = (out.stderr or out.stdout)[:200]
            print(f"  cg {path} attempt {attempt + 1} failed: {err}", flush=True)
        except Exception as e:  # noqa: BLE001 - network flake, retry
            print(f"  cg {path} attempt {attempt + 1} exception: {e}", flush=True)
        time.sleep(2 * (attempt + 1))
    return None


def rpc_call(method, params):
    """One JSON-RPC call to the public Solana endpoint, with backoff on 429."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                       "params": params}).encode()
    for attempt in range(4):
        try:
            req = urllib.request.Request(
                RPC_URL, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.load(resp)
            if "result" in data and data["result"] is not None:
                return data["result"]
            if data.get("error", {}).get("code") == 429:
                time.sleep(3 * (attempt + 1))
                continue
            return None
        except Exception as e:  # noqa: BLE001 - network flake, retry
            print(f"  rpc {method} attempt {attempt + 1} exception: {e}", flush=True)
            time.sleep(3 * (attempt + 1))
    return None


def mint_safety(mint):
    """Check mint/freeze authority on Solana mainnet.

    Returns dict with mint_authority, freeze_authority (address or None),
    verified=True when the chain answered, verified=False after retries.
    """
    res = rpc_call("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
    if res is None:
        return {"verified": False, "mint_authority": None,
                "freeze_authority": None, "supply": None}
    try:
        info = res["value"]["data"]["parsed"]["info"]
        return {"verified": True,
                "mint_authority": info.get("mintAuthority"),
                "freeze_authority": info.get("freezeAuthority"),
                "supply": info.get("supply")}
    except (KeyError, TypeError):
        return {"verified": False, "mint_authority": None,
                "freeze_authority": None, "supply": None}


def fnum(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def score_pool(pool):
    """Score one pool payload. Returns (verdict, factors, receipt_fields)."""
    a = pool["attributes"]
    rels = pool.get("relationships", {})
    base_id = rels.get("base_token", {}).get("data", {}).get("id", "")
    quote_id = rels.get("quote_token", {}).get("data", {}).get("id", "")
    mint = base_id.replace("solana_", "") if base_id.startswith("solana_") else None
    quote = quote_id.replace("solana_", "") if quote_id.startswith("solana_") else ""

    price = fnum(a.get("base_token_price_usd"))
    fdv = fnum(a.get("fdv_usd"))
    reserve = fnum(a.get("reserve_in_usd"))
    vol = a.get("volume_usd") or {}
    vol_h24 = fnum(vol.get("h24"))
    txns = a.get("transactions") or {}
    t_h24 = txns.get("h24") or {}
    traders = t_h24.get("unique_traders")
    chg = a.get("price_change_percentage") or {}
    chg_h24 = fnum(chg.get("h24"))

    created = a.get("pool_created_at")
    age_hours = None
    if created:
        try:
            dt = datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc)
            age_hours = (datetime.now(timezone.utc) - dt).total_seconds() / 3600
        except ValueError:
            age_hours = None

    # Factor A — traction
    a_checks = {
        "reserve_usd>=5000": reserve is not None and reserve >= MIN_RESERVE_USD,
        "volume_h24>=1000": vol_h24 is not None and vol_h24 >= MIN_VOLUME_H24_USD,
        "traders_h24>=20": isinstance(traders, (int, float)) and traders >= MIN_TRADERS_H24,
        "chg_h24>=-30%": chg_h24 is not None and chg_h24 >= MIN_CHG_H24_PCT,
    }
    factor_a = all(a_checks.values())

    # Factor B — safety (needs the chain check)
    safety = mint_safety(mint) if mint else {"verified": False,
                                             "mint_authority": None,
                                             "freeze_authority": None,
                                             "supply": None}
    hard_fail = None
    if safety["verified"]:
        if safety["mint_authority"]:
            hard_fail = "mint authority still live"
        elif safety["freeze_authority"]:
            hard_fail = "freeze authority still live"
    depth_ok = None
    if fdv and reserve is not None:
        depth_ok = (reserve / fdv) >= MIN_RESERVE_TO_FDV if fdv > 0 else False
    b_checks = {
        "mint_authority_revoked": safety["verified"] and safety["mint_authority"] is None,
        "freeze_authority_revoked": safety["verified"] and safety["freeze_authority"] is None,
        "pool_age>=1h": age_hours is not None and age_hours >= MIN_POOL_AGE_HOURS,
        "fdv<=50M": fdv is not None and fdv <= MAX_FDV_USD,
        "reserve/fdv>=0.05": depth_ok is True,
    }
    factor_b = safety["verified"] and all(b_checks.values())

    if hard_fail:
        verdict = "PASS"
        reason = hard_fail
    elif not safety["verified"]:
        verdict = "WATCH" if factor_a else "PASS"
        reason = "safety unverified (Solana RPC did not answer); capped at WATCH"
    elif factor_a and factor_b:
        verdict = "SCOUT"
        reason = "traction and safety both pass"
    elif factor_a or factor_b:
        verdict = "WATCH"
        reason = "only one factor passes"
    else:
        verdict = "PASS"
        reason = "neither factor passes"

    receipt = {
        "pool_address": a.get("address"),
        "pool_name": a.get("name"),
        "dex": rels.get("dex", {}).get("data", {}).get("id"),
        "base_mint": mint,
        "quote_mint": quote,
        "pool_created_at": created,
        "pool_age_hours": round(age_hours, 2) if age_hours is not None else None,
        "price_usd": price,
        "price_change_h24_pct": chg_h24,
        "fdv_usd": fdv,
        "reserve_usd": reserve,
        "volume_h24_usd": vol_h24,
        "txns_h24": {"buys": t_h24.get("buys"), "sells": t_h24.get("sells"),
                     "buyers": t_h24.get("buyers"), "sellers": t_h24.get("sellers"),
                     "unique_traders": traders},
        "reserve_to_fdv": (round(reserve / fdv, 4) if fdv and reserve is not None
                           and fdv > 0 else None),
        "mint_authority": safety["mint_authority"],
        "freeze_authority": safety["freeze_authority"],
        "safety_verified_onchain": safety["verified"],
        "factor_a_traction": {"pass": factor_a, "checks": a_checks},
        "factor_b_safety": {"pass": factor_b, "checks": b_checks},
        "verdict": verdict,
        "reason": reason,
        "checked_at": now_iso(),
    }
    return verdict, receipt


def fetch_pools(endpoint, pages):
    pools = {}
    for page in range(1, pages + 1):
        data = cg_get(endpoint, f"page={page}")
        if not data:
            print(f"  {endpoint} page {page}: no data", flush=True)
            continue
        for pool in data.get("data", []):
            addr = pool.get("attributes", {}).get("address")
            if addr:
                pools[addr] = pool
        print(f"  {endpoint} page {page}: {len(data.get('data', []))} pools", flush=True)
    return pools


def main():
    os.makedirs(DATA, exist_ok=True)
    started = now_iso()
    print(f"[{started}] Longtail Scout scan starting", flush=True)

    pools = {}
    print("Fetching new Solana pools…", flush=True)
    pools.update(fetch_pools("/onchain/networks/solana/new_pools", 2))
    print("Fetching trending Solana pools…", flush=True)
    pools.update(fetch_pools("/onchain/networks/solana/trending_pools", 1))
    print(f"Universe: {len(pools)} unique pools", flush=True)

    receipts = []
    counts = {"SCOUT": 0, "WATCH": 0, "PASS": 0}
    for i, (addr, pool) in enumerate(pools.items(), 1):
        try:
            verdict, receipt = score_pool(pool)
        except Exception as e:  # noqa: BLE001 - one bad pool must not kill the run
            print(f"  pool {addr}: scoring error {e}", flush=True)
            continue
        if verdict in ("SCOUT", "WATCH"):
            try:
                trader.enrich(receipt, pool["attributes"], cg_get, rpc_call)
            except Exception as e:  # noqa: BLE001 - memo must not kill the run
                print(f"  pool {addr}: trader package error {e}", flush=True)
                receipt["trader"] = None
        receipts.append(receipt)
        counts[verdict] += 1
        if i % 10 == 0:
            print(f"  scored {i}/{len(pools)}", flush=True)

    # Newest pools first (most useful for a scout), then highest reserve.
    receipts.sort(key=lambda r: (r["pool_created_at"] or "", -(r["reserve_usd"] or 0)),
                  reverse=True)
    finished = now_iso()
    ledger = {
        "agent": "Longtail Scout",
        "run_started_at": started,
        "run_finished_at": finished,
        "universe_pools": len(pools),
        "receipts": len(receipts),
        "counts": counts,
        "sources": {
            "pools": "CoinGecko Pro API, /onchain/networks/solana/new_pools + trending_pools",
            "safety": "Solana mainnet public RPC, getAccountInfo (jsonParsed)",
            "trader": "CoinGecko tokens/{mint}/info + top_holders; Solana pool account decode + LP mint supply",
            "attribution": "Data from CoinGecko API",
        },
        "rules": {
            "factor_a_traction": "reserve_usd>=5000 AND volume_h24>=1000 AND unique_traders_h24>=20 AND price_change_h24>=-30%",
            "factor_b_safety": "mint+freeze authority revoked AND pool age>=1h AND fdv<=50M AND reserve/fdv>=0.05",
            "hard_fail": "mint or freeze authority live -> PASS",
            "unverified": "Solana RPC silent -> verdict capped at WATCH",
        },
        "receipts_list": receipts,
    }
    # Alerts export: what changed since the previous scan on disk.
    prev = {}
    try:
        with open(os.path.join(DATA, "ledger.json")) as f:
            prev = {r["pool_address"]: r for r in json.load(f)["receipts_list"]}
    except (OSError, ValueError, KeyError):
        pass
    alerts = []
    for r in receipts:
        old = prev.get(r["pool_address"])
        if r["verdict"] == "SCOUT" and (not old or old["verdict"] != "SCOUT"):
            alerts.append({"type": "new_scout", "pool": r["pool_name"],
                           "pool_address": r["pool_address"],
                           "price_usd": r["price_usd"],
                           "risk_score": ((r.get("trader") or {}).get("risk") or {}).get("score"),
                           "paper_eligible": ((r.get("trader") or {}).get("paper_plan") or {}).get("paper_eligible")})
        elif old and old["verdict"] == "SCOUT" and r["verdict"] != "SCOUT":
            alerts.append({"type": "scout_dropped", "pool": r["pool_name"],
                           "pool_address": r["pool_address"],
                           "now": r["verdict"], "reason": r["reason"]})
    with open(os.path.join(DATA, "alerts.json"), "w") as f:
        json.dump({"generated_at": finished, "previous_scan_pools": len(prev),
                   "alerts": alerts,
                   "note": "Diff against the previous ledger on disk. "
                           "Paper only, not financial advice."}, f, indent=2)
    path = os.path.join(DATA, "ledger.json")
    with open(path, "w") as f:
        json.dump(ledger, f, indent=2)
    print(f"[{finished}] done: {counts} — wrote {path}", flush=True)


if __name__ == "__main__":
    main()
