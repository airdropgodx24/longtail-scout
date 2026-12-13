#!/usr/bin/env python3
"""Longtail Scout — trader package (added 13 Dec 2026).

Enriches every SCOUT and WATCH receipt with the due-diligence a trader
actually needs before touching a long-tail pool, from two sources only:

  CoinGecko Pro API
    /onchain/networks/solana/tokens/{mint}/info
        holder count + distribution, GT score, honeypot flag,
        developer address + developer holding %, launchpad state, socials
    /onchain/networks/solana/tokens/{mint}/top_holders?holders=10
        the ten largest holders with LP labels, so concentration can be
        measured with liquidity pools excluded, not flattered by them
    the pool payload itself: 5m/15m/1h/6h/24h price, volume and
        buy/sell transactions (flow pressure and volume velocity)

  Solana mainnet public RPC
    the pool account, decoded where the layout is known and validated
    against the pool's own mints:
      PumpSwap (pAMMBay6...): creator, LP mint, vaults — then the LP
        mint supply. Supply 0 on a live pool means the LP tokens were
        burned; that is read from chain, not assumed from marketing.
      pump.fun bonding curve (6EF8rre...): creator, real reserves,
        complete flag. There is no LP token yet, and the card says so.
      Any other program: LP lock/burn is recorded as UNVERIFIED.

On top of that: a transparent 0-100 risk score (every deduction listed),
constant-product slippage estimates for $100/$500 paper sizes, and a
paper plan with entry conditions, invalidation, scale-out and time stop.

Honest limits, stated on the dashboard too: this is a filter and a risk
memo, not a prediction. The settled track record shows most SCOUTs fell.
Paper rules are simulation rules; the agent places no trades, connects
no wallet, and nothing here is financial advice or a profit promise.
"""
import base64

PUMPSWAP = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
PUMPFUN = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
WINDOWS = ("m5", "m15", "h1", "h6", "h24")
_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58(raw):
    n = int.from_bytes(raw, "big")
    s = ""
    while n:
        n, r = divmod(n, 58)
        s = _B58[r] + s
    return "1" * (len(raw) - len(raw.lstrip(b"\0"))) + s


def _f(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def flow_windows(attrs):
    """Price/volume/buy-sell flow per window, straight from CoinGecko."""
    chg = attrs.get("price_change_percentage") or {}
    vol = attrs.get("volume_usd") or {}
    txns = attrs.get("transactions") or {}
    out = {}
    for w in WINDOWS:
        t = txns.get(w) or {}
        buys, sells = t.get("buys"), t.get("sells")
        total = (buys or 0) + (sells or 0)
        out[w] = {
            "price_change_pct": _f(chg.get(w)),
            "volume_usd": _f(vol.get(w)),
            "buys": buys, "sells": sells,
            "buyers": t.get("buyers"), "sellers": t.get("sellers"),
            "unique_traders": t.get("unique_traders"),
            "buy_share_pct": round(100 * buys / total, 1) if total else None,
        }
    return out


def decode_pool_account(value, base_mint, quote_mint):
    """Decode a Solana pool account where the layout is known.

    Returns a dict, or None when the account is missing. A layout is only
    trusted when the mints inside the account match the pool's mints.
    """
    if not value:
        return None
    program = value.get("owner")
    out = {"program": program, "layout": "unverified",
           "creator": None, "lp_mint": None}
    try:
        d = base64.b64decode(value["data"][0])
    except Exception:  # noqa: BLE001
        return out
    if program == PUMPSWAP and len(d) >= 211:
        mints = {b58(d[43:75]), b58(d[75:107])}
        if base_mint in mints and (not quote_mint or quote_mint in mints):
            out.update(layout="pumpswap", creator=b58(d[11:43]),
                       lp_mint=b58(d[107:139]),
                       base_vault=b58(d[139:171]), quote_vault=b58(d[171:203]))
    elif program == PUMPFUN and len(d) >= 81:
        u64 = lambda o: int.from_bytes(d[o:o + 8], "little")  # noqa: E731
        out.update(layout="pump-fun bonding curve", creator=b58(d[49:81]),
                   complete=bool(d[48]),
                   real_token_reserves=u64(24), real_sol_lamports=u64(32))
    return out


def lp_status(pool_acct, rpc_call):
    """LP burn/lock, verified onchain where possible, else unverified."""
    if not pool_acct:
        return {"status": "unverified", "detail": "pool account not read"}
    if pool_acct["layout"] == "pump-fun bonding curve":
        return {"status": "bonding curve",
                "detail": "no LP token exists yet; liquidity is the curve"}
    if pool_acct["layout"] == "pumpswap" and pool_acct.get("lp_mint"):
        res = rpc_call("getTokenSupply", [pool_acct["lp_mint"]])
        amount = None
        try:
            amount = int(res["value"]["amount"])
        except (TypeError, KeyError, ValueError):
            pass
        if amount == 0:
            return {"status": "LP burned (verified)",
                    "detail": "LP mint supply is 0 on Solana mainnet",
                    "lp_mint": pool_acct["lp_mint"], "lp_supply": 0}
        if amount is not None:
            return {"status": "LP outstanding",
                    "detail": "LP tokens exist; no lock verified by this agent",
                    "lp_mint": pool_acct["lp_mint"], "lp_supply": amount}
        return {"status": "unverified", "detail": "LP supply RPC did not answer",
                "lp_mint": pool_acct["lp_mint"]}
    return {"status": "unverified",
            "detail": f"layout of program {pool_acct.get('program')} not decoded"}


def risk_score(r, t):
    """0-100, higher is safer. Every deduction is named; no black box."""
    score, notes = 100, []

    def cut(points, why):
        nonlocal score
        score -= points
        notes.append(f"-{points} {why}")

    h = t.get("holders") or {}
    if not h or (h.get("count") is None and not h.get("top")):
        cut(15, "holder data unverified")
    else:
        top = h.get("top10_non_lp_pct")
        if top is not None:
            if top > 50: cut(30, f"top-10 non-LP holders {top:.0f}%")
            elif top > 35: cut(20, f"top-10 non-LP holders {top:.0f}%")
            elif top > 25: cut(10, f"top-10 non-LP holders {top:.0f}%")
        big = h.get("largest_non_lp_pct")
        if big is not None:
            if big > 15: cut(20, f"largest non-LP wallet {big:.0f}%")
            elif big > 10: cut(12, f"largest non-LP wallet {big:.0f}%")
            elif big > 5: cut(6, f"largest non-LP wallet {big:.0f}%")
        n = h.get("count")
        if n is not None:
            if n < 100: cut(15, f"only {n} holders")
            elif n < 300: cut(8, f"{n} holders")
            elif n < 1000: cut(4, f"{n} holders")
    dev = (t.get("developer") or {}).get("holding_pct")
    if dev is not None:
        if dev > 10: cut(20, f"developer holds {dev:.0f}%")
        elif dev > 5: cut(12, f"developer holds {dev:.0f}%")
        elif dev > 2: cut(6, f"developer holds {dev:.0f}%")
    liq = r.get("reserve_usd") or 0
    if liq < 10_000: cut(15, "liquidity under $10k")
    elif liq < 25_000: cut(8, "liquidity under $25k")
    elif liq < 50_000: cut(4, "liquidity under $50k")
    lp = (t.get("lp") or {}).get("status", "unverified")
    if lp == "LP outstanding": cut(15, "LP tokens outstanding, lock unverified")
    elif lp == "unverified": cut(10, "LP lock/burn unverified")
    elif lp == "bonding curve": cut(8, "still on bonding curve")
    flow = t.get("flow") or {}
    share = (flow.get("h1") or {}).get("buy_share_pct")
    if share is not None:
        if share < 40: cut(10, f"sellers dominate 1h flow ({share:.0f}% buys)")
        elif share < 47: cut(5, f"1h flow slightly sell-heavy ({share:.0f}% buys)")
    h1 = (flow.get("h1") or {}).get("price_change_pct")
    if h1 is not None:
        if h1 > 100: cut(10, f"up {h1:.0f}% in 1h — chase risk")
        elif h1 > 50: cut(5, f"up {h1:.0f}% in 1h")
        elif h1 < -25: cut(10, f"down {abs(h1):.0f}% in 1h")
    if t.get("is_honeypot") == "yes":
        cut(50, "CoinGecko honeypot flag")
    gt = t.get("gt_score")
    if gt is not None and gt < 40:
        cut(10, f"GT score {gt:.0f}")
    age = r.get("pool_age_hours")
    if age is not None:
        if age < 6: cut(8, "pool under 6h old")
        elif age < 24: cut(4, "pool under 24h old")
    score = max(0, min(100, score))
    grade = ("lower risk" if score >= 70 else "moderate risk" if score >= 55
             else "high risk" if score >= 40 else "extreme risk")
    return {"score": score, "grade": grade, "deductions": notes}


def paper_plan(r, t):
    """Simulation rules only. No trade is placed, ever."""
    price, liq = r.get("price_usd"), r.get("reserve_usd") or 0
    flow = t.get("flow") or {}
    m15 = (flow.get("m15") or {}).get("price_change_pct")
    share = (flow.get("h1") or {}).get("buy_share_pct")
    checks = {
        "verdict is SCOUT": r.get("verdict") == "SCOUT",
        "risk score >= 55": (t.get("risk") or {}).get("score", 0) >= 55,
        "not chasing (15m move <= +35%)": m15 is None or m15 <= 35,
        "1h buy share >= 45%": share is None or share >= 45,
        "LP not outstanding": (t.get("lp") or {}).get("status") != "LP outstanding",
    }
    size = round(min(100.0, 0.005 * liq), 2) if liq else 0
    side = liq / 2 if liq else None
    slip = {f"${s}": (round(100 * s / (side + s), 2) if side else None)
            for s in (100, 500)}
    return {
        "paper_eligible": all(checks.values()),
        "entry_checks": checks,
        "paper_size_usd": size,
        "size_rule": "min($100, 0.5% of pool liquidity)",
        "est_slippage_pct": slip,
        "slippage_note": "constant-product estimate on half the reserve; "
                         "fees and MEV not included",
        "reference_price_usd": price,
        "invalidation": "-25% from reference, or liquidity down 30%, "
                        "or 1h buy share under 40%",
        "scale_out": "sell half at +50%, rest at +100% (paper)",
        "time_stop": "24h, then settle whatever the price is",
    }


def enrich(receipt, attrs, cg_get, rpc_call):
    """Attach the trader package to one SCOUT/WATCH receipt, in place."""
    mint = receipt.get("base_mint")
    t = {"flow": flow_windows(attrs), "holders": None, "developer": None,
         "gt_score": None, "is_honeypot": None, "lp": None, "pool_account": None}
    vol24 = receipt.get("volume_h24_usd")
    liq = receipt.get("reserve_usd")
    h1vol = (t["flow"].get("h1") or {}).get("volume_usd")
    t["volume_to_liquidity_24h"] = round(vol24 / liq, 2) if vol24 and liq else None
    t["volume_velocity"] = (round(24 * h1vol / vol24, 2)
                            if h1vol is not None and vol24 else None)
    if mint:
        info = cg_get(f"/onchain/networks/solana/tokens/{mint}/info")
        a = ((info or {}).get("data") or {}).get("attributes") or {}
        if a:
            holders = a.get("holders") or {}
            t["gt_score"] = _f(a.get("gt_score"))
            t["gt_score_details"] = a.get("gt_score_details")
            t["is_honeypot"] = a.get("is_honeypot")
            t["developer"] = {"address": a.get("developer_address"),
                              "holding_pct": _f(a.get("developer_holding_percentage"))}
            t["launchpad"] = a.get("launchpad_details")
            t["socials"] = {k: a.get(k) for k in
                            ("websites", "twitter_handle", "telegram_handle",
                             "discord_url") if a.get(k)}
            t["holders"] = {
                "count": holders.get("count"),
                "distribution_pct": holders.get("distribution_percentage"),
                "last_updated": holders.get("last_updated"),
                "top": [], "top10_non_lp_pct": None, "largest_non_lp_pct": None}
        top = cg_get(f"/onchain/networks/solana/tokens/{mint}/top_holders",
                     "holders=10")
        rows = (((top or {}).get("data") or {}).get("attributes") or {}
                ).get("holders") or []
        if rows:
            if t["holders"] is None:
                t["holders"] = {"count": None, "distribution_pct": None,
                                "last_updated": None}
            parsed = [{"rank": x.get("rank"), "address": x.get("address"),
                       "label": x.get("label"),
                       "percentage": _f(x.get("percentage")),
                       "value_usd": _f(x.get("value"))} for x in rows]
            non_lp = [x for x in parsed if (x["label"] or "").upper() != "LP"
                      and x["percentage"] is not None]
            t["holders"].update(
                top=parsed,
                top10_non_lp_pct=round(sum(x["percentage"] for x in non_lp), 2),
                largest_non_lp_pct=(max(x["percentage"] for x in non_lp)
                                    if non_lp else None),
                lp_share_pct=round(sum(x["percentage"] or 0 for x in parsed
                                       if (x["label"] or "").upper() == "LP"), 2))
    res = rpc_call("getAccountInfo",
                   [receipt["pool_address"], {"encoding": "base64"}])
    t["pool_account"] = decode_pool_account(
        (res or {}).get("value"), mint, receipt.get("quote_mint"))
    t["lp"] = lp_status(t["pool_account"], rpc_call)
    creator = (t["pool_account"] or {}).get("creator")
    dev = (t.get("developer") or {}).get("address")
    t["creator_onchain"] = creator
    t["creator_matches_developer"] = (creator == dev) if creator and dev else None
    t["risk"] = risk_score(receipt, t)
    t["paper_plan"] = paper_plan(receipt, t)
    receipt["trader"] = t
    return receipt
