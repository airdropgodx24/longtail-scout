#!/usr/bin/env python3
"""Longtail Scout — render the public dashboard from the ledger + calibration.

Reads data/ledger.json and data/calibration.json (written by the agent runs)
and writes docs/index.html. No API keys, no live fetches: the page is a
static snapshot of the last run, rebuilt every time the agent runs.
"""
import csv
import html
import json
import os
import statistics
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
DOCS = os.path.join(ROOT, "docs")


def fmt_usd(v):
    if v is None:
        return "—"
    if v >= 1_000_000:
        return f"${v / 1_000_000:.2f}M"
    if v >= 1_000:
        return f"${v / 1_000:.1f}k"
    return f"${v:,.0f}"


def fmt_price(v):
    if v is None:
        return "—"
    if v >= 1:
        return f"${v:,.4f}"
    if v >= 0.01:
        return f"${v:.4f}"
    return f"${v:.8g}"


def fmt_pct(v):
    if v is None:
        return "—"
    sign = "+" if v >= 0 else ""
    return f"{sign}{v:.1f}%"


def esc(s):
    return html.escape(str(s)) if s is not None else ""


def trader_html(r):
    t = r.get("trader")
    if not t:
        return ""
    h = t.get("holders") or {}
    risk = t.get("risk") or {}
    plan = t.get("paper_plan") or {}
    lp = t.get("lp") or {}
    dev = t.get("developer") or {}
    def pct(v): return f"{v:.1f}%" if isinstance(v, (int, float)) else "unverified"
    rows = ""
    for w in ("m5", "m15", "h1", "h6", "h24"):
        f = (t.get("flow") or {}).get(w) or {}
        rows += (f"<tr><td>{w}</td><td>{fmt_pct(f.get('price_change_pct'))}</td>"
                 f"<td>{fmt_usd(f.get('volume_usd'))}</td>"
                 f"<td>{f.get('buys') if f.get('buys') is not None else '—'} / "
                 f"{f.get('sells') if f.get('sells') is not None else '—'}</td>"
                 f"<td>{pct(f.get('buy_share_pct'))}</td></tr>")
    tops = "".join(
        f"<li>#{x.get('rank')} {esc((x.get('address') or '')[:10])}… "
        f"{pct(x.get('percentage'))}{' · ' + esc(x['label']) if x.get('label') else ''}</li>"
        for x in (h.get("top") or []))
    ded = "".join(f"<li>{esc(x)}</li>" for x in risk.get("deductions", [])) or "<li>none</li>"
    checks = "".join(f"<li>{'✓' if ok else '✗'} {esc(k)}</li>"
                     for k, ok in (plan.get("entry_checks") or {}).items())
    slip = plan.get("est_slippage_pct") or {}
    return f"""
    <div class="trader">
      <p class="r-safety"><strong>Risk score {risk.get('score')}/100 — {esc(risk.get('grade'))}</strong>
      · LP: {esc(lp.get('status'))} · GT {f"{t['gt_score']:.0f}" if t.get('gt_score') is not None else '—'}
      · honeypot: {esc(t.get('is_honeypot') or 'unverified')}</p>
      <div class="r-grid">
        <div><span class="k">Holders</span><br><strong>{h.get('count') if h.get('count') is not None else 'unverified'}</strong></div>
        <div><span class="k">Top-10 non-LP</span><br><strong>{pct(h.get('top10_non_lp_pct'))}</strong></div>
        <div><span class="k">Largest wallet</span><br><strong>{pct(h.get('largest_non_lp_pct'))}</strong></div>
        <div><span class="k">Developer</span><br><strong>{pct(dev.get('holding_pct'))}</strong></div>
        <div><span class="k">Vol / liquidity</span><br><strong>{t.get('volume_to_liquidity_24h') if t.get('volume_to_liquidity_24h') is not None else '—'}x</strong></div>
        <div><span class="k">Volume velocity</span><br><strong>{t.get('volume_velocity') if t.get('volume_velocity') is not None else '—'}x</strong></div>
      </div>
      <p class="r-safety"><strong>Paper plan:</strong> {'eligible' if plan.get('paper_eligible') else 'not eligible'}
      · size ${plan.get('paper_size_usd')} ({esc(plan.get('size_rule'))})
      · est. slippage $100 {slip.get('$100')}% / $500 {slip.get('$500')}%<br>
      Invalidation: {esc(plan.get('invalidation'))}. Scale out: {esc(plan.get('scale_out'))}.
      Time stop: {esc(plan.get('time_stop'))}. Simulation only — no trade placed.</p>
      <details><summary>Trader memo — flow, holders, risk deductions</summary>
        <div class="r-detail">
        <div class="table-wrap"><table class="pass">
        <tr><th>Window</th><th>Price</th><th>Volume</th><th>Buys / sells</th><th>Buy share</th></tr>
        {rows}</table></div>
        <p><strong>LP:</strong> {esc(lp.get('detail'))}
        · creator onchain {esc((t.get('creator_onchain') or 'unverified')[:12])}
        · developer {esc((dev.get('address') or 'unverified')[:12])}</p>
        <p><strong>Top holders (CoinGecko, LP labelled)</strong></p><ul>{tops or '<li>unverified</li>'}</ul>
        <p><strong>Risk deductions</strong></p><ul>{ded}</ul>
        <p><strong>Paper entry checks</strong></p><ul>{checks}</ul>
        </div>
      </details>
    </div>"""


def receipt_card(r):
    badge = {"SCOUT": "fired", "WATCH": "watch", "PASS": "pass"}[r["verdict"]]
    pool_url = f"https://www.geckoterminal.com/solana/pools/{r['pool_address']}"
    solscan = (f"https://solscan.io/token/{r['base_mint']}"
               if r.get("base_mint") else "#")
    a = r["factor_a_traction"]["checks"]
    b = r["factor_b_safety"]["checks"]
    a_list = "".join(
        f"<li>{'✓' if ok else '✗'} {esc(k)}</li>" for k, ok in a.items())
    b_list = "".join(
        f"<li>{'✓' if ok else '✗'} {esc(k)}</li>" for k, ok in b.items())
    safety = ("verified onchain — mint and freeze authority revoked"
              if r["safety_verified_onchain"] and not r["mint_authority"]
              and not r["freeze_authority"]
              else ("verified onchain — authority live" if r["safety_verified_onchain"]
                    else "NOT verified — Solana RPC did not answer"))
    return f"""
  <article class="receipt is-{badge}">
    <div class="r-top"><span class="badge {badge}">{r['verdict']}</span>
    <span class="r-status">{esc(r['reason'])}</span></div>
    <h3><a href="{pool_url}" target="_blank" rel="noopener">{esc(r['pool_name'])}</a></h3>
    <p class="r-meta">Pool <a href="{pool_url}" target="_blank" rel="noopener">{esc(r['pool_address'][:12])}…</a>
    · {esc(r['dex'] or '—')} · age {r['pool_age_hours']}h · checked {esc(r['checked_at'])}
    · <a href="{solscan}" target="_blank" rel="noopener">Solscan</a></p>
    <div class="r-grid">
      <div><span class="k">Price</span><br><strong>{fmt_price(r['price_usd'])}</strong></div>
      <div><span class="k">24h change</span><br><strong>{fmt_pct(r['price_change_h24_pct'])}</strong></div>
      <div><span class="k">Liquidity</span><br><strong>{fmt_usd(r['reserve_usd'])}</strong></div>
      <div><span class="k">24h volume</span><br><strong>{fmt_usd(r['volume_h24_usd'])}</strong></div>
      <div><span class="k">FDV</span><br><strong>{fmt_usd(r['fdv_usd'])}</strong></div>
      <div><span class="k">24h traders</span><br><strong>{r['txns_h24']['unique_traders'] if r['txns_h24']['unique_traders'] is not None else '—'}</strong></div>
    </div>
    <p class="r-safety"><strong>Safety:</strong> {esc(safety)}
    · reserve/FDV {r['reserve_to_fdv'] if r['reserve_to_fdv'] is not None else '—'}</p>
    {trader_html(r)}
    <details><summary>Factor checks</summary>
      <div class="r-detail"><p><strong>Factor A — traction</strong></p><ul>{a_list}</ul>
      <p><strong>Factor B — safety</strong></p><ul>{b_list}</ul></div>
    </details>
  </article>"""


def main():
    with open(os.path.join(DATA, "ledger.json")) as f:
        led = json.load(f)
    with open(os.path.join(DATA, "calibration.json")) as f:
        cal = json.load(f)
    try:
        with open(os.path.join(DATA, "settlement.json")) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {"tracked": [], "settlements": []}
    settled = [s for s in st.get("settlements", []) if s.get("return_pct") is not None]
    if settled:
        rets = [s["return_pct"] for s in settled]
        pos = sum(1 for x in rets if x > 0)
        settlement_note = (
            f"{len(settled)} SCOUTs settled at least 24h after scouting: "
            f"{pos} positive, {len(rets)-pos} negative, median "
            f"{statistics.median(rets):.2f}%, best {max(rets):+.2f}%, "
            f"{sum(1 for x in rets if x <= -99)} fell 99% or more. "
            "Published good or bad: revoked authorities and traction do not "
            "make a long-tail token safe to hold. Raw file: settlement.json.")
    else:
        settlement_note = "No SCOUTs settled yet."

    # Paper portfolio: $100 into every settled SCOUT, held to settlement.
    # Stops are NOT back-simulated: only entry and settlement prices were
    # recorded, so pretending to know the path between them would be fiction.
    paper_rows = [{"pool": x["pool_name"], "pool_address": x["pool_address"],
                   "scouted_at": x["scouted_at"], "return_pct": x["return_pct"],
                   "paper_in_usd": 100,
                   "paper_out_usd": round(100 * (1 + x["return_pct"] / 100), 2)}
                  for x in settled]
    invested = 100 * len(paper_rows)
    value = round(sum(x["paper_out_usd"] for x in paper_rows), 2)
    pending = [x for x in st.get("tracked", []) if x.get("status") == "pending"]
    paper = {"rule": "$100 paper into every SCOUT, held to 24h+ settlement; "
                     "no stops back-simulated (path between prices unknown); "
                     "fees, slippage and MEV excluded, so real results would be worse",
             "settled_positions": len(paper_rows), "invested_usd": invested,
             "value_usd": value,
             "pnl_usd": round(value - invested, 2) if invested else 0,
             "pnl_pct": round(100 * (value - invested) / invested, 2) if invested else None,
             "open_tracked": len(pending), "positions": paper_rows}
    paper_note = (f"$100 paper into every settled SCOUT: {len(paper_rows)} positions, "
                  f"${invested:,} in, ${value:,.2f} out ({paper['pnl_pct']:+.1f}%), "
                  f"{len(pending)} still tracked. Fees, slippage and MEV excluded, "
                  "so real trading would be worse. Stops are not back-simulated: "
                  "only entry and settlement prices were recorded. This is the "
                  "honest base rate the trader memo has to beat, not a sales pitch."
                  if invested else "No settled paper positions yet.")

    recs = led["receipts_list"]
    counts = led["counts"]
    scouts = [r for r in recs if r["verdict"] == "SCOUT"]
    watches = [r for r in recs if r["verdict"] == "WATCH"]
    passes = [r for r in recs if r["verdict"] == "PASS"]
    run_at = led["run_finished_at"].replace("T", " ").replace("Z", " UTC")

    def pass_row(r):
        pool_url = f"https://www.geckoterminal.com/solana/pools/{r['pool_address']}"
        return (f"<tr><td><a href=\"{pool_url}\" target=\"_blank\" "
                f"rel=\"noopener\">{esc(r['pool_name'])}</a></td>"
                f"<td>{fmt_price(r['price_usd'])}</td>"
                f"<td>{fmt_usd(r['reserve_usd'])}</td>"
                f"<td>{fmt_pct(r['price_change_h24_pct'])}</td>"
                f"<td>{esc(r['reason'])}</td></tr>")

    cal_note = (
        f"Measured {cal['measured_at'][:10]} on {cal['n_pools']} trending pools: "
        f"a pool that spiked 20%+ on $1,000+ volume held its price 7 days later "
        f"{cal['signal_hold_rate'] * 100:.1f}% of the time (n={cal['n_signal']}), "
        f"vs {cal['base_hold_rate'] * 100:.1f}% for all pools. "
        f"Median 7-day return: signal {cal['median_span_return_signal_pct']}% vs "
        f"all {cal['median_span_return_all_pct']}%. Small sample — the signal is a "
        f"filter for attention, not a predictor. The forward ledger below is the real test.")
    if cal["n_signal"] < 5:
        cal_note += " The signal group is tiny (n<5); read it as an anecdote, not a result."

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Longtail Scout — the Solana long tail, with receipts</title>
<style>
  :root {{ --paper:#f6f4ef; --ink:#1c1917; --purple:#3b1d8f; --purple-deep:#241259; --teal:#0d7a5f; --amber:#b45309; --card:#ffffff; --line:#e7e1d3; --muted:#6b6455; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--paper); color:var(--ink); font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif; }}
  .band {{ background:linear-gradient(135deg,var(--purple) 0%,var(--purple-deep) 100%); color:#f5f0ff; }}
  .band-inner {{ max-width:920px; margin:0 auto; padding:34px 20px 30px; display:flex; gap:20px; align-items:center; flex-wrap:wrap; }}
  h1 {{ margin:0; font-family:Georgia,'Times New Roman',serif; font-size:38px; letter-spacing:.4px; }}
  .tag {{ margin:6px 0 0; max-width:560px; line-height:1.5; color:#d9ccf5; font-size:15.5px; }}
  .live-pill {{ margin-left:auto; text-align:right; }}
  .live-pill .pill {{ display:inline-block; background:#14f195; color:#1c1917; font-weight:700; font-size:12px; letter-spacing:1px; padding:5px 12px; border-radius:999px; }}
  .live-pill .when {{ display:block; margin-top:8px; font-size:13px; color:#c9b8f0; }}
  .wrap {{ max-width:920px; margin:0 auto; padding:26px 20px 64px; }}
  .stats {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:14px; margin:4px 0 20px; }}
  .stat {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px; box-shadow:0 1px 3px rgba(28,25,23,.05); }}
  .stat .n {{ font-family:Georgia,serif; font-size:34px; font-weight:700; color:var(--purple); line-height:1; }}
  .stat .l {{ margin-top:6px; font-size:13px; color:var(--muted); }}
  .panels {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; margin-bottom:8px; }}
  @media (max-width:680px) {{ .panels {{ grid-template-columns:1fr; }} h1 {{ font-size:30px; }} }}
  .panel {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:20px; box-shadow:0 1px 3px rgba(28,25,23,.05); }}
  .panel h2 {{ margin:0 0 8px; font-family:Georgia,serif; font-size:19px; color:var(--purple); }}
  .panel p {{ margin:0; line-height:1.6; color:#3f3a30; }}
  h2.section {{ font-family:Georgia,serif; color:var(--purple); font-size:24px; margin:30px 0 4px; }}
  .section-sub {{ color:var(--muted); margin:0 0 8px; font-size:14.5px; }}
  .howto {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; margin:14px 0 6px; }}
  @media (max-width:680px) {{ .howto {{ grid-template-columns:1fr; }} }}
  .step {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px 20px; box-shadow:0 1px 3px rgba(28,25,23,.05); }}
  .step .sn {{ display:inline-block; background:var(--purple); color:#fff; font-weight:700; font-size:12px; letter-spacing:1px; padding:3px 10px; border-radius:999px; margin-bottom:8px; }}
  .step h3 {{ margin:0 0 6px; font-family:Georgia,serif; font-size:17px; color:var(--purple); }}
  .step p {{ margin:0; line-height:1.6; color:#3f3a30; font-size:14.5px; }}
  .howto-note {{ background:#ece6f7; border:1px solid var(--line); border-radius:14px; padding:16px 20px; margin:6px 0 0; line-height:1.65; color:#3f3a30; font-size:14.5px; }}
  details.fold {{ margin:26px 0 0; }}
  details.fold > summary {{ cursor:pointer; font-family:Georgia,serif; color:var(--purple); font-size:22px; font-weight:700; list-style:none; display:flex; align-items:center; gap:10px; }}
  details.fold > summary::-webkit-details-marker {{ display:none; }}
  details.fold > summary::after {{ content:"+"; margin-left:auto; font-size:22px; color:var(--amber); font-weight:700; }}
  details.fold[open] > summary::after {{ content:"–"; }}
  details.fold .fold-body {{ margin-top:12px; }}
  .receipt {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:22px; margin:16px 0; box-shadow:0 1px 3px rgba(28,25,23,.05); }}
  .receipt.is-fired {{ border-left:6px solid var(--teal); }}
  .receipt.is-watch {{ border-left:6px solid #d9a514; }}
  .receipt.is-pass {{ border-left:6px solid #c9bfa3; }}
  .r-top {{ display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; gap:10px; flex-wrap:wrap; }}
  .badge {{ font-size:11.5px; font-weight:700; letter-spacing:1px; padding:4px 11px; border-radius:999px; }}
  .badge.fired {{ background:var(--teal); color:#fff; }}
  .badge.watch {{ background:#efe3b0; color:#6b5a00; }}
  .badge.pass {{ background:#efe8d3; color:#6b6455; }}
  .r-status {{ font-size:13px; color:var(--muted); font-style:italic; }}
  .receipt h3 {{ margin:0 0 6px; font-family:Georgia,serif; font-size:20px; line-height:1.35; }}
  .receipt h3 a {{ color:var(--purple); text-decoration:none; }}
  .receipt h3 a:hover {{ text-decoration:underline; }}
  .r-meta {{ font-size:13px; color:var(--muted); margin:0 0 14px; }}
  .r-meta a {{ color:var(--amber); font-weight:600; text-decoration:none; }}
  .r-meta a:hover {{ text-decoration:underline; }}
  .r-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(120px,1fr)); gap:10px; margin:6px 0 12px; }}
  .r-grid .k {{ font-size:11px; font-weight:700; letter-spacing:.8px; text-transform:uppercase; color:var(--amber); }}
  .r-safety {{ margin:0 0 6px; line-height:1.55; font-size:14.5px; }}
  details {{ margin-top:10px; border-top:1px dashed var(--line); padding-top:12px; }}
  summary {{ cursor:pointer; font-weight:600; color:var(--purple); font-size:14.5px; }}
  .r-detail p {{ line-height:1.65; margin:12px 0 4px; color:#3f3a30; }}
  .r-detail ul {{ margin:4px 0 10px; padding-left:20px; line-height:1.6; color:#3f3a30; font-size:14.5px; }}
  table.pass {{ width:100%; border-collapse:collapse; font-size:14px; margin-top:10px; }}
  table.pass th, table.pass td {{ text-align:left; padding:8px 10px; border-bottom:1px solid var(--line); }}
  table.pass th {{ color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.6px; }}
  table.pass a {{ color:var(--purple); font-weight:600; text-decoration:none; }}
  .table-wrap {{ overflow-x:auto; }}
  footer {{ margin-top:40px; font-size:13px; line-height:1.6; color:var(--muted); border-top:1px solid var(--line); padding-top:16px; }}
</style>
</head>
<body>
<div class="band">
  <div class="band-inner">
    <div>
      <h1>Longtail Scout</h1>
      <p class="tag">An agent that reads the Solana long tail and shows its work. Every token it flags carries the live numbers behind the call, checked against Solana itself.</p>
      <p class="tag" style="margin-top:10px; font-weight:700; color:#14f195;">Not financial advice. No trades placed. The agent publishes what it sees; every decision stays with you.</p>
    </div>
    <div class="live-pill"><span class="pill">LIVE SCAN</span><span class="when">run {esc(run_at)}</span></div>
  </div>
</div>
<div class="wrap">
<section class="stats">
  <div class="stat"><div class="n">{counts['SCOUT']}</div><div class="l">scouted this run</div></div>
  <div class="stat"><div class="n">{counts['WATCH']}</div><div class="l">watchlist only</div></div>
  <div class="stat"><div class="n">{counts['PASS']}</div><div class="l">passed over</div></div>
  <div class="stat"><div class="n">{led['universe_pools']}</div><div class="l">pools scanned</div></div>
</section>

<section class="panels">
  <div class="panel">
    <h2>Calibration scoreboard</h2>
    <p>{esc(cal_note)}</p>
  </div>
  <div class="panel">
    <h2>Forward settlement — the real scoreboard</h2>
    <p>{esc(settlement_note)}</p>
  </div>
  <div class="panel">
    <h2>Paper portfolio — $100 per SCOUT</h2>
    <p>{esc(paper_note)}</p>
  </div>
  <div class="panel">
    <h2>Trader memo, every SCOUT and WATCH</h2>
    <p>Holder count and top-10 concentration with LP excluded, developer holding, GT and honeypot flags from CoinGecko; LP burn read from the Solana pool account and LP mint supply where the layout is known, unverified where it is not; 5m to 24h buy/sell flow, volume velocity, slippage estimates, a 0-100 risk score with every deduction named, and paper entry, invalidation, scale-out and time-stop rules. Exports: <a href="scouts.csv">scouts.csv</a>, <a href="alerts.json">alerts.json</a>, <a href="paper.json">paper.json</a>. A memo is not a prediction and nothing here promises profit.</p>
  </div>
  <div class="panel">
    <h2>Published discipline</h2>
    <p>{led['universe_pools']} pools scanned, {len(recs)} scored with receipts, {counts['SCOUT']} scouted. One factor alone never scouts. A token in freefall (down more than 30% in 24h) can only reach the watchlist, never a scout.</p>
  </div>
</section>

<details class="fold"><summary>How Longtail Scout works</summary><div class="fold-body">
<p class="section-sub">Two independent factors must agree before the agent scouts a token. One factor alone never scouts.</p>
<div class="howto">
  <div class="step"><span class="sn">STEP 1</span><h3>Scan the long tail</h3><p>Each run pulls the newest and trending Solana pools from the CoinGecko API — the tokens being created and traded right now, not a hand-picked list. Every number below comes from that live pull.</p></div>
  <div class="step"><span class="sn">STEP 2</span><h3>Factor A: traction</h3><p>Is anyone actually using it? Liquidity of $5,000 or more, 24h volume of $1,000 or more, 20 or more traders in 24h, and not down more than 30% in a day. Real activity, not a dead pool with a price.</p></div>
  <div class="step"><span class="sn">STEP 3</span><h3>Factor B: safety</h3><p>Can it rug? The agent checks the token mint on Solana mainnet itself: mint authority and freeze authority must both be revoked, the pool must be at least an hour old, FDV under $50M, and liquidity at least 5% of FDV. A live mint authority is an instant pass, whatever the volume.</p></div>
  <div class="step"><span class="sn">STEP 4</span><h3>Scout, watch, or pass</h3><p>Both factors pass: SCOUT, with the full receipt. Exactly one passes: WATCH, with the reason shown. Neither passes, or a safety red flag: PASS. If the Solana check cannot be verified, the token is capped at WATCH — the agent never scouts on an unverified safety claim.</p></div>
</div>
<p class="howto-note"><strong>How to verify any call:</strong> each receipt links the pool on GeckoTerminal and the token on Solscan. The price, liquidity, volume, trader count and the mint-authority check were all recorded at the time shown; open the links and check them yourself. ledger.json holds the latest scan only; git history and data/settlement.json in the repo are the cross-run record. <strong>Honest limits:</strong> a SCOUT passed traction checks and had mint and freeze authority revoked when checked. Revoked authorities do not stop liquidity leaving — it is not a prediction that the price goes up, and the settled track record in the repo shows most SCOUTs fell. The calibration panel above says plainly what the momentum signal did and did not do over the last week.</p>
</div></details>

<h2 class="section">Scouted — {len(scouts)} tokens</h2>
<p class="section-sub">Both factors passed. Newest pools first.</p>
{''.join(receipt_card(r) for r in scouts) if scouts else '<p>No tokens scouted on this run.</p>'}

<h2 class="section">Watchlist — {len(watches)} tokens</h2>
<p class="section-sub">One factor passed. The reason each one stopped short is on its card.</p>
{''.join(receipt_card(r) for r in watches) if watches else '<p>Nothing on the watchlist this run.</p>'}

<details class="fold"><summary>Passed over — {len(passes)} tokens</summary><div class="fold-body">
<p class="section-sub">Neither factor passed, or a safety red flag. Shown so the filter is auditable, not just its hits.</p>
<div class="table-wrap"><table class="pass">
<tr><th>Pool</th><th>Price</th><th>Liquidity</th><th>24h</th><th>Why it passed</th></tr>
{''.join(pass_row(r) for r in passes)}
</table></div>
</div></details>

<footer>
<p><strong>Data from CoinGecko API.</strong> Pool and price data: CoinGecko Pro API (onchain endpoints, network solana). Safety checks: Solana mainnet public RPC (getAccountInfo). Raw receipts: <a href="ledger.json">ledger.json</a> · calibration: <a href="calibration.json">calibration.json</a> · settlement: <a href="settlement.json">settlement.json</a> · source: <a href="https://github.com/airdropgodx24/longtail-scout">github.com/airdropgodx24/longtail-scout</a>.</p>
<p>Built 7–15 Dec 2026 for the CoinGecko Long Tail hackathon (AI Agents track, Superteam Earn) by Edmund Abua. Run finished {esc(run_at)}. This page rebuilds every time the agent runs; the numbers above are the last run, not a live feed.</p>
</footer>
</div>
</body>
</html>"""

    os.makedirs(DOCS, exist_ok=True)
    with open(os.path.join(DOCS, "index.html"), "w") as f:
        f.write(html_doc)
    with open(os.path.join(DOCS, "paper.json"), "w") as f:
        json.dump(paper, f, indent=2)
    with open(os.path.join(DOCS, "scouts.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["verdict", "pool", "pool_address", "mint", "price_usd",
                    "liquidity_usd", "volume_h24_usd", "holders",
                    "top10_non_lp_pct", "developer_pct", "lp_status",
                    "risk_score", "paper_eligible", "paper_size_usd"])
        for r in scouts + watches:
            t = r.get("trader") or {}
            h = t.get("holders") or {}
            w.writerow([r["verdict"], r["pool_name"], r["pool_address"],
                        r.get("base_mint"), r["price_usd"], r["reserve_usd"],
                        r["volume_h24_usd"], h.get("count"),
                        h.get("top10_non_lp_pct"),
                        (t.get("developer") or {}).get("holding_pct"),
                        (t.get("lp") or {}).get("status"),
                        (t.get("risk") or {}).get("score"),
                        (t.get("paper_plan") or {}).get("paper_eligible"),
                        (t.get("paper_plan") or {}).get("paper_size_usd")])
    for name in ("ledger.json", "calibration.json", "settlement.json", "alerts.json"):
        if not os.path.exists(os.path.join(DATA, name)):
            continue
        with open(os.path.join(DATA, name)) as f:
            data = json.load(f)
        with open(os.path.join(DOCS, name), "w") as f:
            json.dump(data, f, indent=2)
    print(f"Wrote {os.path.join(DOCS, 'index.html')} "
          f"({len(html_doc)} bytes), scout={len(scouts)} watch={len(watches)} "
          f"pass={len(passes)}")


if __name__ == "__main__":
    main()
