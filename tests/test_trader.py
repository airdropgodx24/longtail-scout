import base64, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "agent"))
import trader

def test_flow():
    f = trader.flow_windows({"price_change_percentage": {"h1": "10"},
        "volume_usd": {"h1": "5000"},
        "transactions": {"h1": {"buys": 60, "sells": 40, "unique_traders": 80}}})
    assert f["h1"]["buy_share_pct"] == 60.0 and f["h1"]["volume_usd"] == 5000
    assert f["m5"]["buy_share_pct"] is None

def _acct(program, raw):
    return {"owner": program, "data": [base64.b64encode(raw).decode(), "base64"]}

def test_pumpswap_decode_validates_mints():
    raw = bytearray(301)
    raw[43:75] = bytes(32); raw[75:107] = bytes([1])*32
    base, quote = trader.b58(bytes(32)), trader.b58(bytes([1])*32)
    d = trader.decode_pool_account(_acct(trader.PUMPSWAP, bytes(raw)), base, quote)
    assert d["layout"] == "pumpswap"
    d2 = trader.decode_pool_account(_acct(trader.PUMPSWAP, bytes(raw)), "WrongMint", quote)
    assert d2["layout"] == "unverified"  # never trust a mismatched layout

def test_lp_burned_only_on_zero_supply():
    acct = {"layout": "pumpswap", "lp_mint": "LP", "program": trader.PUMPSWAP}
    assert trader.lp_status(acct, lambda m,p: {"value":{"amount":"0"}})["status"].startswith("LP burned")
    assert trader.lp_status(acct, lambda m,p: {"value":{"amount":"9"}})["status"] == "LP outstanding"
    assert trader.lp_status(acct, lambda m,p: None)["status"] == "unverified"
    assert trader.lp_status({"layout":"unverified","program":"X"}, lambda m,p: None)["status"] == "unverified"

def test_risk_and_paper():
    r = {"reserve_usd": 8000, "pool_age_hours": 3, "verdict": "SCOUT", "price_usd": 1.0}
    t = {"holders": {"count": 50, "top10_non_lp_pct": 60, "largest_non_lp_pct": 20},
         "developer": {"holding_pct": 12}, "lp": {"status": "LP outstanding"},
         "flow": {"h1": {"buy_share_pct": 30, "price_change_pct": 150}, "m15": {"price_change_pct": 80}},
         "is_honeypot": "unknown", "gt_score": 30}
    risk = trader.risk_score(r, t); t["risk"] = risk
    assert risk["score"] < 40 and risk["deductions"]
    assert trader.paper_plan(r, t)["paper_eligible"] is False
    clean = {"holders": {"count": 5000, "top10_non_lp_pct": 15, "largest_non_lp_pct": 3},
             "developer": {"holding_pct": 0}, "lp": {"status": "LP burned (verified)"},
             "flow": {"h1": {"buy_share_pct": 55, "price_change_pct": 10}, "m15": {"price_change_pct": 5}},
             "is_honeypot": "unknown", "gt_score": 70}
    r2 = dict(r, reserve_usd=200000, pool_age_hours=72)
    clean["risk"] = trader.risk_score(r2, clean)
    plan = trader.paper_plan(r2, clean)
    assert clean["risk"]["score"] >= 90 and plan["paper_eligible"] is True
    assert plan["paper_size_usd"] == 100 and plan["est_slippage_pct"]["$500"] > plan["est_slippage_pct"]["$100"]

if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"): fn(); print(name, "ok")
