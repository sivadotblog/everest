# Everest — notes for Claude

Read this first in any session on this repo. Full research behind these notes:
[docs/research/2026-11-30-strategy-review.md](docs/research/2026-11-30-strategy-review.md).

## Ground rules (from the owner)

- **Stateless, always.** Everest never knows anyone's portfolio, fills, or
  entry dates. Every signal, target, and clock is derived from price data and
  Everest's own events. Never design a feature around "when the user bought".
- **Keep it simple.** One rank key, a few gates. Add a feature only with clear
  backtest evidence; park the rest in the backlog below.
- All tunables live in `config.yaml → analyzer`; no magic constants in code.

## Decisions (2026-11-30)

- Rank key stays `net_legs_per_year`. It measures how much a name swings
  (predicts harvest count, IC 0.40), not returns (IC ≈ 0). Don't re-tune it on
  2023–26 data: a tuned blend failed out of sample, and the universe was
  pruned on 2026-08-05 with the same metric (hindsight bias).
- **Shipped:** per-BUY-signal +10% targets with a 90-trading-day expiry
  (`reliability.buy_signal_status`), and display-only look-alike grouping
  (`report.mark_twins`: corr ≥ 0.9 and vol within 1.25×). Neither changes rank.
- **Rejected by backtest:** trend filters (close > SMA200, SMA50 > SMA200,
  SPY regime), vol-scaled thresholds, +15% target, 40-day expiry.

## Parked backlog (not built; needs a backtest before shipping)

1. Trap-risk badge: 0–4 score (lonely dip vs SPY, healthy market breadth,
   shallow vs 50-day, first rung). Score 4 → 55% harvest in 90d vs 90% at 0–1,
   but adds little once the 90-day expiry exists.
2. 1-year trend column: 1y net legs and 6m momentum vs the 7y rank; flag when
   1y < half of 7y. Flagged STLD early; didn't improve returns.
3. Rung label on each BUY ("rung 2 · −33% from peak").
4. Depth-based demotion: demote when the current dip passes ~−40% from the
   chain's starting anchor, regardless of leg count (today's chained gate
   counts legs, so a few big gap-downs evade it).
5. Recent-only gates with hysteresis: chained/parabolic look at the last
   1–2 years, flip only after 2 month-ends (TRGP jumped 574 → 7 in a month;
   TQQQ crossed the loser line 8 times in 23 months).
6. Re-run the research on the full pre-prune pool (2,961 tickers) before any
   rank change.

User habit, not a feature: park idle cash in SPY/T-bills (second-biggest gain
in the backtest).
