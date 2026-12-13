# Longtail Scout

An agent that reads the Solana long tail and shows its work.

Every run, Longtail Scout pulls the newest and trending Solana pools from the
CoinGecko API, checks each token's mint on Solana mainnet itself, and issues a
verdict — **SCOUT**, **WATCH**, or **PASS** — with a full evidence receipt.
Every number on the dashboard is traceable to the live data behind it.

**Live demo:** https://airdropgodx24.github.io/longtail-scout/

**Built 7–15 December 2026 for the CoinGecko Long Tail hackathon** (AI Agents
track, Superteam Earn). This is a new project, written from scratch during the
hackathon. It reuses an approach from the author's earlier Proof of Edge agent
(evidence receipts + a calibration scoreboard), but the product, the data
sources, the scoring rules, and the dashboard are all new.

![Longtail Scout dashboard](screenshots/dashboard-desktop.png)
![Longtail Scout on mobile](screenshots/dashboard-mobile.png)

## How it works

Two independent factors must agree before the agent scouts a token. One factor
alone never scouts.

1. **Scan the long tail.** Each run pulls new Solana pools (2 pages) and
   trending Solana pools (1 page) from the CoinGecko API — the tokens being
   created and traded right now, not a hand-picked list.
2. **Factor A — traction.** Liquidity ≥ $5,000, 24h volume ≥ $1,000,
   ≥ 20 traders in 24h, and 24h price change ≥ −30%. A token down more than
   30% in a day is exit volume, not traction; it can only reach the
   watchlist.
3. **Factor B — safety.** The agent checks the token mint on Solana mainnet
   (public RPC `getAccountInfo`): mint authority and freeze authority must
   both be revoked, the pool must be at least an hour old, FDV ≤ $50M, and
   liquidity ≥ 5% of FDV. A live mint authority is an instant PASS, whatever
   the volume.
4. **Scout, watch, or pass.** Both factors pass: SCOUT. Exactly one passes:
   WATCH, with the reason shown. Neither passes, or a safety red flag: PASS.
   If the Solana safety check cannot be verified, the verdict is capped at
   WATCH — the agent never scouts on an unverified safety claim.

Every verdict carries a receipt: price, 24h change, liquidity, 24h volume,
FDV, trader count, pool age, the mint/freeze authority result, and both
factor checklists, with the pool linked on GeckoTerminal and the token on
Solscan.

## The trader memo (added 13 December 2026)

A shortlist alone leaves a trader to redo the due diligence by hand, so every
SCOUT and WATCH now carries a full memo (`agent/trader.py`):

- **Holders:** count and distribution from CoinGecko Token Info, plus the ten
  largest holders with LP labels from `top_holders` — concentration is
  measured with liquidity pools **excluded**, so a big LP cannot flatter it.
- **Developer and creator:** developer address and holding % from CoinGecko,
  and the pool creator decoded from the Solana pool account itself.
- **LP burn/lock, verified or labelled:** PumpSwap pool accounts are decoded
  (layout trusted only when the mints inside match the pool) and the LP mint
  supply is read from mainnet — supply 0 on a live pool means LP burned,
  read from chain, not assumed. Bonding curves have no LP token yet and say
  so. Raydium, Meteora and anything else: **unverified**, never guessed.
- **Flow:** 5m/15m/1h/6h/24h price, volume, buys, sells and buy share,
  volume-to-liquidity and volume velocity (1h volume annualised against 24h).
- **Risk score 0-100** with every deduction named on the card — concentration,
  developer holding, holder count, liquidity, LP state, sell-heavy flow,
  chase risk, honeypot flag, GT score, pool age. No black box.
- **Paper plan:** entry checks, size capped at min($100, 0.5% of liquidity),
  constant-product slippage estimates for $100/$500, invalidation (-25%, or
  liquidity -30%, or 1h buy share under 40%), scale-out at +50%/+100%, 24h
  time stop. Simulation rules only; no trade is placed.
- **Paper portfolio:** $100 into every settled SCOUT, held to settlement —
  28 positions, $2,800 in, $1,911.34 out (-31.7%) at the 13 December run,
  fees/slippage/MEV excluded so real trading would be worse. Stops are not
  back-simulated, because only entry and settlement prices were recorded and
  inventing the path between them would be fiction.
- **Alerts and exports:** `alerts.json` diffs each scan against the previous
  one (new SCOUTs, dropped SCOUTs), `scouts.csv` and `paper.json` are
  published beside the dashboard for a trader's own tools.

The memo does not change the SCOUT rules and does not claim an edge. It makes
the risk visible before anyone touches a pool, and the losing paper portfolio
stays on the front page as the base rate to beat. Nothing here promises profit.

## Calibration scoreboard

The dashboard publishes two honest measurements:

- **7-day lookback** (measured at build time from real CoinGecko OHLCV):
  trending pools that spiked 20%+ on $1,000+ volume held their price 7 days
  later 42.9% of the time (n=7), vs 41.7% for all pools (n=48). Median 7-day
  return: signal −2.3% vs all −6.6%. The signal is a filter for attention,
  not a predictor — and the page says so, with the sample size beside the
  number.
- **Forward settlement** (`data/settlement.json`, `agent/recheck.py`):
  scouted pools are registered with their entry price and re-priced from
  CoinGecko at least 24 hours later. As of 11 December 2026: 28 tracked,
  **22 settled, 6 positive / 16 negative, median -21.77%**, mean -25.2%,
  best +49.76%, and 3 fell 99% or more. By 13 December: 28 settled,
  6 positive, median -24.66%, 4 fell 99% or more. Re-checks run daily, so actual
  windows were 24.8 to 48.7 hours, not exactly 24h. `data/ledger.json`
  holds only the latest scan, so a SCOUT that vanishes between scans before
  a re-check sees it is never registered; git history and the settlement
  file are the cross-run record. The lesson is published, not hidden:
  revoked authorities and real traction do not make a long-tail token safe
  to hold.

## Setup

```bash
git clone https://github.com/airdropgodx24/longtail-scout.git
cd longtail-scout
cp .env.example .env   # then put your CoinGecko Pro API key in .env
set -a; . ./.env; set +a   # load it (the code reads environment variables)
python3 agent/scout.py        # scan + score + write data/ledger.json
python3 agent/calibration.py  # 7-day lookback (slow, ~2 min; run daily at most)
python3 agent/recheck.py      # settle SCOUTs at least 24h old
python3 agent/build_site.py   # rebuild docs/index.html from the data
```

Requirements: Python 3.10+, no third-party packages (standard library only).
The CoinGecko calls go through `agent/coingecko_api.py`, which reads the key
from the `COINGECKO_PRO_API_KEY` environment variable and never logs it.
Never commit `.env` or any real key.

To keep the demo live, re-run the scan on a schedule (e.g. every 6 hours)
and re-publish `docs/`:

```bash
bash agent/refresh.sh
```

## How CoinGecko API is used

CoinGecko API data is the core of the product — every number the agent acts
on comes from it:

- `GET /onchain/networks/solana/new_pools` — the universe: pools just created.
- `GET /onchain/networks/solana/trending_pools` — the universe: pools being
  traded now, and the calibration universe.
- `GET /onchain/networks/solana/pools/{pool}/ohlcv/day` — daily candles for
  the 7-day lookback calibration.
- `GET /onchain/networks/solana/tokens/{address}` — token name, supply, FDV
  for receipts.
- `GET /onchain/networks/solana/pools/{address}` — re-prices scouted pools
  for settlement.
- `GET /onchain/networks/solana/tokens/{address}/info` — holder count and
  distribution, GT score, honeypot flag, developer address and holding.
- `GET /onchain/networks/solana/tokens/{address}/top_holders` — the ten
  largest holders with LP labels, for non-LP concentration.
- The pool payload's 5m-24h transactions and volume windows drive the flow
  and velocity numbers. Analyst access (500k calls, 500 RPM) leaves the
  scheduled refresh far inside quota; the binding limit is the public
  Solana RPC, which the agent backs off on.

Data from CoinGecko API. Prices and pool data are shown with attribution
wherever they appear on the dashboard.

## How Solana is used

Solana onchain data is the safety leg, and it decides verdicts:

- Every candidate mint is checked against Solana mainnet via the public RPC
  (`getAccountInfo`, `jsonParsed`): mint authority and freeze authority must
  both be revoked for a SCOUT. A live mint authority is a hard fail.
- Pool addresses link out to GeckoTerminal (Solana pools) and tokens to
  Solscan, so any verdict can be checked against the chain.
- All scanned pools are Solana DEX pools (quote SOL, USDC, or WBTC pairs on
  Solana DEXes).
- The pool account itself is decoded where the layout is known and validated
  against the pool's mints (PumpSwap, pump.fun bonding curve), and the LP
  mint supply is read with `getTokenSupply` to verify LP burn onchain.

## Honest limits

- A SCOUT passed traction checks and had mint and freeze authority revoked
  when checked. Revoked authorities do not stop liquidity leaving. It is
  **not** a prediction that the price goes up. The calibration panel reports what the
  momentum signal actually did over the last week: no measurable edge at this
  sample size.
- New pools under an hour old cannot pass the safety factor (age rule), so
  the freshest launches sit in PASS until they age — by design.
- If the Solana RPC is unreachable or rate-limited, safety is recorded as
  unverified and the verdict is capped at WATCH. The agent never invents a
  holder count, a safety result, or a price.
- Paper only: the agent publishes what it sees. It places no trades, holds no
  funds, and asks for no wallet connection. Holder labels are CoinGecko's;
  an unlabelled exchange wallet counts as a normal wallet. LP lock is only
  ever claimed when the chain proves burn; everything else is unverified.
  The risk score is a transparent heuristic, not a calibrated probability.

## Files

- `agent/scout.py` — the scan/score loop (CoinGecko + Solana RPC).
- `agent/calibration.py` — the 7-day lookback measurement.
- `agent/recheck.py` — forward settlement of scouted pools.
- `data/settlement.json` — every tracked SCOUT, entry and re-check price.
- `agent/trader.py` — the trader memo: holders, developer, LP verification,
  flow, risk score, paper plan.
- `tests/test_trader.py` — unit tests (flow, layout validation, LP burn,
  risk and paper rules). Run: `python3 tests/test_trader.py`.
- `agent/build_site.py` — renders `docs/index.html` from the data, plus
  `paper.json`, `scouts.csv` and `alerts.json` exports.
- `agent/refresh.sh` — one-command rescan + rebuild.
- `agent/coingecko_api.py` — thin CoinGecko Pro client (env-var key, no logs).
- `data/ledger.json` — the latest run's receipts. `data/calibration.json` —
  the lookback numbers. Both are also published under `docs/` for inspection.
- `docs/index.html` — the public dashboard (GitHub Pages).

## Author

Edmund Abua — solo. GitHub: [@airdropgodx24](https://github.com/airdropgodx24) ·
X: [@KryptonUnicorn](https://x.com/KryptonUnicorn) · Telegram: @sundilhan
