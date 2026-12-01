# Strategy review — 2026-11-30

Point-in-time rebuild of the leaderboard at 42 month-ends (2023-06 → 2026-11)
using Everest's own `report.compute_leaderboard_rows` and `config.yaml` (it
reproduced the live 2026-11-28 board row for row), on yfinance adjusted closes
through 2026-11-27. Five parallel analyses: two stock deep-dives, a ranking
study, a portfolio backtest, and a study of BUYs that got stuck.

## Biases to keep in mind

- The 616-ticker universe was chosen on 2026-08-05 by ranking 2,961 tickers
  with Everest's own 7-year metric and keeping the top 600, so any earlier
  date uses hindsight. Rebuilt with the 2,353 pruned tickers added back on four
  dates, the top 15 overlapped 8–13 names with similar forward returns
  (e.g. 2024-06: +48.9% full pool vs +54.7% pruned universe, SPY +37.1%):
  real but not dominant.
- 2023–26 was a bull market with fast V-shaped recoveries. Fills at the close,
  no fees, slippage, or taxes.

## What the ranking predicts

Monthly Spearman IC of `net_legs_per_year`, steady non-loser names
(~290–405 per month); t uses non-overlapping windows.

| Target | Mean IC | t |
|---|---|---|
| Forward 3m return | 0.002 | 0.1 |
| Forward 6m return | 0.039 | 1.5 |
| +10% harvests in next 6m | 0.395 | 11.4 (0.10 with volatility held constant) |
| Forward 6m max drawdown | −0.526 | −12.2 |
| Below entry 90 days later | +0.148 | 2.8 |

- Top-15 beta to SPY 1.71; alpha −0.43%/month (t −0.9).
- Clean period only (snapshots 2026-07 → 10): top 15 −8% to −13% to
  2026-11-27, vs SPY −2% to −5%.
- Concentration: on 2026-11-28 the top 15 was about 6 independent bets
  (SPXL = UPRO; SMH/SOXX 0.99; 9 of 15 correlate > 0.6 with semis).

## Portfolio backtest ($100k, 2023-12-29 → 2026-11-27, top-15 list, 10 slots)

| Strategy | Final | CAGR | Max DD |
|---|---|---|---|
| 90-day expiry + idle cash in SPY | $211k | 29.4% | −29.0% |
| Today's rules + idle cash in SPY | $181k | 22.7% | −25.4% |
| 90-day expiry | $174k | 21.1% | −27.1% |
| −15% stop loss | $166k | 19.2% | −23.1% |
| SPY buy & hold | $158k | 17.1% | −18.8% |
| Today's rules (−10% buy, +10% from entry) | $154k | 15.9% | −23.0% |
| Trend filter close > SMA200 | $141k | 12.6% | −26.6% |
| 40-day expiry | $127k | 8.4% | −26.8% |

The 90-day expiry beat today's rules from 24 of 24 monthly start dates. Under
today's rules, 47% of position-days sat in lots older than 90 trading days,
and the open lots at the end were down 22% on average (CMG −39% after 604
days).

## BUYs that got stuck (283 BUY events, top-30 names, 2023-07 → 2026-08)

- Harvested within 30/60/90/180 days: 45% / 64% / 76% / 87%; ever: 93%.
- Trap score (one point each: fell >10 points more than SPY during the drop;
  >50% of the universe above its 50-day average; close within 8% of its own
  50-day average; first rung of a chain): harvested within 90 days 90% at
  score 0–1 and 55% at score 4. Out-of-sample AUC 0.63–0.69.
- A lot still stuck at day 90 earned about the same over the next 90 days as a
  fresh BUY (median +10.9% vs +10.4%), so exiting it costs little.
- Deeper rungs were harvested more reliably than first rungs (91% vs 74%
  within 90 days), partly a survivorship effect.

## STLD case (the trigger for this review)

Everest's last BUYs on STLD were harvested at +12.0%, +10.5%, +10.0%; the
2026-08-19 BUY took 71 days and scored 4/4 on the trap flags. STLD's 7-year
rank stayed 9–14 while its 1-year net legs fell from 7 to 4 and its 6-month
momentum went from +59% to −14%.
