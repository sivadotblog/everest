"""
Anchor-reset threshold events and the per-ticker oscillation summary.

The rule: start at the first close as the anchor; every time the close moves
+/- threshold_pct from the current anchor, log an event and reset the anchor
to that close.

The summary is deliberately descriptive, not a composite score. The goal is
dip-cycle compounding: a ticker that prints many +/-N% legs while net-trending
up offers many +N% harvests per year. What matters is:

  * the SURPLUS of harvests over dips (``net_legs_per_year`` — the ranking
    key: (n_up - n_down) / span_years. Two things make an oscillator good:
    a favorable up/down ratio (quality) and a high leg count (frequency) —
    neither alone is enough. VICI's ratio is fine (10 up / 8 down = 1.25x)
    but it barely moves (0.4 net legs/yr); SPXL's ratio is worse (1.44x)
    but it moves constantly (2.8 net legs/yr) and still lands ahead of
    VICI. The subtraction is the fusion: every up leg is a harvest, every
    down leg is capital committed, and the difference per year is how fast
    the two accumulate against each other — it is a count with units, not
    a weighted blend),
  * how RELIABLY its dips resolve (``net_dips_per_year`` / ``recovery_rate``
    — down->up transitions minus down->down, per year, and P(recovery |
    dip) — kept as context: a ticker whose dips chain a lot but still nets
    positive legs, like SPXL, is worth seeing separately from one that
    resolves cleanly, like LLY),
  * how many POSITIVE oscillations it printed (``up_legs_per_year`` — kept
    as context; ranking on it alone rewarded raw chop: MIDU hit #2 with
    nearly as many down legs as up),
  * that the drift over the window is positive (``trend_positive`` — a
    down-trender is excluded no matter how nicely it swings),
  * context: CAGR (growth), max drawdown (volatility), and the best-fit
    steady growth trend (``trend_growth_pct`` / ``trend_price`` /
    ``vs_trend_pct`` — the same least-squares line the chart explorer draws
    as its dashed trend line, kept in sync with ``fitGrowthTrend`` in
    public/js/sma-chart.js).

Consecutive down legs are never treated as failures — a stock that fell -10%
three times and then recovered is oscillation richness, not three failed
trades. There are no Wilson bounds or recovery-time statistics: per-dip "time
to recover" is ill-defined when dips overlap, and everything subjective is
left to the chart explorer.

Two deliberate gates exist besides the trend filter. The *parabolic* flag:
a ticker that spiked (e.g. 3x+) from its trailing 12-month low anywhere in
the window (CIFR $3 -> $25) prints lots of legs from a one-way regime shift,
not a repeatable dip-cycle — its oscillation history is unreliable, so it is
flagged (``parabolic``) and ranked below steady oscillators like QQQ/SPY.
The flag is recency-limited: only a spike inside the trailing
``parabolic_recency_days`` demotes (DIG tripled in 2022, then oscillated
cleanly for 4 years — stale evidence should not outrank fresh behavior).
``max_run_up_pct`` (the largest gain from any trailing-window low, full
window) and ``recent_run_up_pct`` (same, recency window only — the flag's
actual basis) are always reported so the evidence is never hidden.

The *chained_dips* flag: a ticker whose down legs chain deep (NET once
printed six -10% legs in a row, ~-47% compounded from the first BUY) makes
each BUY signal a weak promise — capital rides far underwater before the +10%
harvest. Flagged when the longest run of consecutive down legs reaches
``chained_max_down_streak``, or when runs of ``chained_deep_run_len``+ have
happened ``chained_deep_run_count`` or more times (depth once is an episode;
depth repeatedly is a pattern — CRWD went 4-deep twice without ever hitting
5). ``max_down_streak`` and ``deep_down_runs`` are always reported as the
evidence. Same philosophy as parabolic: gates and tiers with one visible
yes/no judgment each, never a weighted composite score.

The *short_history* flag targets a failure mode ``thin_history`` misses: a
newly-listed, highly volatile single-stock leveraged ETF (LMTL, AVGU — both
listed within the last year) can print 20+ legs on nothing but
leverage-inflated chop and clear ``min_events`` easily, ranking in the top
tier of the leaderboard on a ``net_legs_per_year`` rate that is a real leg
count divided by a denominator the ticker never earned — it never lived
through most of the configured lookback window. Flagged when ``span_years``
(the ticker's actual price-history span) falls short of ``min_history_years``
— the caller multiplies ``lookback_years`` by some fraction (leaving slack:
an established ticker's fetch window rarely spans exactly ``lookback_years``
once weekends and holidays trim the boundary days) and passes the product in.
Same evidence-quality family as thin_history — sorted at the same tier — but
triggered by calendar span instead of leg count, since a ticker can clear one
gate while failing the other.

Pure functions only (no network) so the math is unit-testable in isolation.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

DEFAULT_RECENT_WINDOW_DAYS = 30
DEFAULT_PARABOLIC_WINDOW_DAYS = 365
DEFAULT_PARABOLIC_MAX_RUN_UP_PCT = 200.0
# A spike only taints the record while it is recent: DIG tripled in the 2022
# oil rebound but has oscillated cleanly for 4 years since — flagging it until
# the episode rolls off the 5y lookback punishes stale evidence. Two years
# matches the horizon over which the leg counts are supposed to be predictive.
DEFAULT_PARABOLIC_RECENCY_DAYS = 730
# Each -N% leg compounds: at N=10 a 5-deep chain puts the first-rung BUY ~41%
# underwater before recovery (6-deep ~47%). Five is where the pain crosses
# from "scale-in richness" into "reliability problem". Depth is not the only
# axis: a ticker that goes 4-deep (~-34%) repeatedly (CRWD: twice in 5y) is a
# pattern, not an episode — one 4-deep chain (SPXL, 2022) stays clean.
DEFAULT_CHAINED_MAX_DOWN_STREAK = 5
DEFAULT_CHAINED_DEEP_RUN_LEN = 4
DEFAULT_CHAINED_DEEP_RUN_COUNT = 2
# A rate needs a denominator: QQUP ranked #16 on 8 legs from a single year of
# history. Below this many completed legs the ticker is flagged thin_history
# and sorted below every proven steady name.
DEFAULT_MIN_EVENTS = 10
# Short-history gate: None means off (the pure-function default). Production
# always passes a value — main.py computes lookback_years * min_history_fraction.
DEFAULT_MIN_HISTORY_YEARS = None
# Loser gate: None means off (the pure-function default). Production always
# passes config analyzer.loser_max_up_down_ratio — a ticker with
# n_up <= ratio * n_down has no clear up/down edge and moves to the Losers page.
DEFAULT_LOSER_MAX_UP_DOWN_RATIO = None

# BUY-signal expiry: every -N% leg is a BUY signal with its own +N% target
# (the signal's close x (1 + N%)). A signal that hasn't closed at its target
# within this many trading days EXPIRES — the stateless exit for a dip that
# never resolved. Backtest 2024-01 -> 2026-11 (top-15 list, 10 slots): a
# 90-day expiry beat hold-until-target from 24 of 24 monthly start dates
# ($174k vs $154k on $100k); 40 days was too short, 60-120 all worked.
# None means off (the pure-function default); production passes config.
DEFAULT_BUY_EXPIRY_DAYS = None

# Direction labels for action_side: which side the next threshold event
# would print (BUY = the next event would be a down leg you could buy;
# SELL = the next event would be an up leg you could sell). Whether and when
# to act is the investor's decision — there is no position tracking anywhere.
SIGNAL_BUY = "BUY"
SIGNAL_SELL = "SELL"

_DAYS_PER_YEAR = 365.25
_EPS = 1e-9


def find_threshold_events(df: pd.DataFrame, threshold_pct: float) -> pd.DataFrame:
    """Walk the price series and emit an event every time price moves
    +/- threshold_pct from the current anchor, then reset the anchor.
    """
    anchor_price = float(df.loc[0, "close"])
    anchor_date = df.loc[0, "date"]

    events: list[dict] = [{
        "date": anchor_date,
        "price": anchor_price,
        "direction": "start",
        "pct_from_anchor": 0.0,
    }]

    for i in range(1, len(df)):
        price = float(df.loc[i, "close"])
        date = df.loc[i, "date"]
        pct = (price - anchor_price) / anchor_price * 100

        if pct >= threshold_pct:
            events.append({
                "date": date, "price": price,
                "direction": "up", "pct_from_anchor": pct,
            })
            anchor_price = price
        elif pct <= -threshold_pct:
            events.append({
                "date": date, "price": price,
                "direction": "down", "pct_from_anchor": pct,
            })
            anchor_price = price

    return pd.DataFrame(events)


def buy_signal_status(prices: pd.DataFrame, events: pd.DataFrame,
                      threshold_pct: float, expiry_days: int,
                      as_of: date, recent_window_days: int) -> dict:
    """Track every BUY signal (each -N% leg) against its own +N% target.

    Stateless: the "entry" is the signal's own close, never anyone's real
    fill, so every viewer sees the same thing. Each BUY resolves as

      * harvested — some later close reached ``price * (1 + N%)``;
      * expired   — ``expiry_days`` trading days (price bars) passed without
                    that close; the exit is the close on the expiry bar;
      * open      — neither yet.

    Unlike the anchor-based SELL level (which drops with every deeper leg),
    each BUY keeps its own target, so a chain of dips shows one open signal
    per rung.

    Returns ``open_buys`` (oldest first: date, price, target, age_days,
    days_left) and ``expired_buys`` (signals whose expiry bar falls in the
    trailing ``recent_window_days``: date, price, target, expired_on,
    exit_price, exit_return_pct) — the "BUY expired: exit" notices.
    """
    out = {"open_buys": [], "expired_buys": []}
    closes = prices["close"].to_numpy(dtype=float)
    dates = pd.DatetimeIndex(prices["date"])
    last = len(closes) - 1
    window_start = as_of - timedelta(days=recent_window_days)
    downs = events[events["direction"] == "down"]
    for ev_date, ev_price in zip(downs["date"], downs["price"]):
        i = int(dates.searchsorted(pd.Timestamp(ev_date)))
        p = float(ev_price)
        target = p * (1 + threshold_pct / 100)
        after = closes[i + 1:i + 1 + expiry_days]
        # Same comparison as find_threshold_events, so a harvest here is
        # exactly a close that would have printed a +N% leg from this price.
        if np.any((after - p) / p * 100 >= threshold_pct):
            continue
        sig = {"date": dates[i].strftime("%Y-%m-%d"), "price": round(p, 4),
               "target": round(target, 4)}
        age = last - i
        if age < expiry_days:
            out["open_buys"].append({**sig, "age_days": age,
                                     "days_left": expiry_days - age})
            continue
        j = i + expiry_days
        if dates[j].date() > window_start:
            out["expired_buys"].append({
                **sig, "expired_on": dates[j].strftime("%Y-%m-%d"),
                "exit_price": round(float(closes[j]), 4),
                "exit_return_pct": round((closes[j] / p - 1) * 100, 2)})
    return out


def _cagr_and_max_drawdown(close: np.ndarray, span_days: int) -> tuple[float, float]:
    """Annualized return and worst peak-to-trough drawdown (both as fractions).

    ``max_drawdown`` is <= 0 (e.g. -0.42 = a 42% drawdown).
    """
    cagr = 0.0
    years = span_days / _DAYS_PER_YEAR
    if years > _EPS and close[0] > _EPS:
        cagr = float((close[-1] / close[0]) ** (1.0 / years) - 1.0)
    running_max = np.maximum.accumulate(close)
    max_drawdown = float(((close - running_max) / running_max).min())
    return cagr, max_drawdown


def fit_growth_trend(dates: pd.Series, close: np.ndarray) -> dict | None:
    """Best-fit steady growth rate: a least-squares line on ln(close) against
    years since the first date, using centered sums (not ``np.polyfit``).

    Mirrors ``fitGrowthTrend`` in public/js/sma-chart.js exactly — the two
    implementations must be kept in sync; ``test_growth_trend_matches_chart_js``
    in test_analyzer.py checks that they agree.

    Returns ``trend_growth_pct`` (the fit's implied annualized growth rate),
    ``trend_price`` (the fitted line's value on the last date), and
    ``vs_trend_pct`` (the last close vs. that value — negative means the
    ticker sits below its own trend). ``None`` when fewer than two closes are
    positive (log(0) would poison the fit) or every positive close falls on
    the same date (zero variance in years, so no line can be fit).
    """
    years = (dates - dates.iloc[0]).dt.days.to_numpy(dtype=float) / _DAYS_PER_YEAR
    pos = close > 0
    if pos.sum() < 2:
        return None
    x, y = years[pos], np.log(close[pos])
    dx = x - x.mean()
    sxx = float((dx * dx).sum())
    if sxx <= 0:
        return None
    slope = float((dx * (y - y.mean())).sum()) / sxx
    intercept = float(y.mean()) - slope * float(x.mean())
    trend = float(np.exp(intercept + slope * years[-1]))
    res = {
        "trend_growth_pct": (float(np.exp(slope)) - 1) * 100,
        "trend_price": trend,
        "vs_trend_pct": (float(close[-1]) / trend - 1) * 100,
    }
    return res if all(np.isfinite(v) for v in res.values()) else None


def _run_up_series(prices: pd.DataFrame, window_days: int) -> pd.Series:
    """Per-day % gain over the lowest close in the trailing ``window_days``
    window: close[t] / min(close[t-window .. t]) - 1, as a percentage. Daily
    closes, no averaging — catches a spike even if it later plateaued or
    retraced. The caller decides how far back to search the series.
    """
    closes = pd.Series(prices["close"].to_numpy(dtype=float),
                       index=pd.DatetimeIndex(prices["date"]))
    # Some cached feeds deliver out-of-order rows; time-based rolling demands
    # a monotonic index.
    closes = closes.sort_index()
    rolling_low = closes.rolling(f"{window_days}D").min()
    run_up = (closes / rolling_low - 1.0) * 100
    return run_up[np.isfinite(run_up)]


def compute_oscillation_summary(prices: pd.DataFrame,
                                threshold_pct: float = 10.0,
                                as_of: date | None = None,
                                recent_window_days: int = DEFAULT_RECENT_WINDOW_DAYS,
                                parabolic_window_days: int = DEFAULT_PARABOLIC_WINDOW_DAYS,
                                parabolic_max_run_up_pct: float = DEFAULT_PARABOLIC_MAX_RUN_UP_PCT,
                                parabolic_recency_days: int = DEFAULT_PARABOLIC_RECENCY_DAYS,
                                chained_max_down_streak: int = DEFAULT_CHAINED_MAX_DOWN_STREAK,
                                chained_deep_run_len: int = DEFAULT_CHAINED_DEEP_RUN_LEN,
                                chained_deep_run_count: int = DEFAULT_CHAINED_DEEP_RUN_COUNT,
                                min_events: int = DEFAULT_MIN_EVENTS,
                                min_history_years: float | None = DEFAULT_MIN_HISTORY_YEARS,
                                buy_expiry_days: int | None = DEFAULT_BUY_EXPIRY_DAYS) -> dict:
    """One ticker's oscillation summary over the supplied price window.

    Parameters
    ----------
    prices : DataFrame with columns ['date', 'close'], ascending by date.
    threshold_pct : the +/-N% move that defines one leg.
    as_of : anchor date for the recent-events window (default: the last price
        date, so the output is stable regardless of when it is viewed).

    Returns a dict with the leg counts, ``net_legs_per_year`` (the ranking
    key: (n_up - n_down) / span_years — surplus of harvests over dips, so
    both a favorable up/down ratio and a high leg count are rewarded, and
    neither alone is enough), ``net_dips_per_year`` / ``recovery_rate``
    (context: dips resolved minus dips deepened per year, and P(recovery |
    dip); ``recovery_rate`` is ``None`` when there were no dips — no
    evidence is not perfection), ``avg_days_to_recover`` (context:
    average calendar days from a -N% leg to the +N% leg right after it;
    ``None`` when no dip resolved), ``up_legs_per_year`` (context: completed
    +N% recoveries per year), ``thin_history`` (fewer than ``min_events``
    completed legs — the rates have no denominator to stand on),
    ``span_years`` / ``short_history`` (calendar-span gate: flagged when the
    ticker's actual price history is shorter than ``min_history_years`` — a
    newly-listed ticker never lived through most of the lookback window it is
    being rated over, even if it cleared ``min_events`` on volatility alone),
    ``trend_positive`` (drift filter), ``max_run_up_pct`` / ``recent_run_up_pct`` / ``parabolic`` (spike
    gate: largest gain from a trailing ``parabolic_window_days`` low; flagged
    when the recent value — within ``parabolic_recency_days`` of ``as_of`` —
    reaches ``parabolic_max_run_up_pct``), ``max_down_streak`` / ``chained_dips``
    (dip-chain gate: longest run of consecutive down legs; flagged when it
    reaches ``chained_max_down_streak``), CAGR / max-drawdown context,
    ``trend_growth_pct`` / ``trend_price`` / ``vs_trend_pct`` (best-fit
    steady growth trend — a least-squares line on log price, the same fit
    the chart explorer draws as its dashed trend line; ``vs_trend_pct`` is
    the latest close vs. that line, negative = below trend; all three are
    ``None`` when fewer than two closes are positive or every positive
    close shares one date), the current streak, ``current_price`` (last
    close), ``action_side`` /
    ``action_price`` (the next price level that would print a threshold
    event — a BUY at 100 sets the next trigger at SELL >= 110; deliberately
    not called a "signal": it is a level to compare against the current
    price, not a recommendation — whether and when to act is the investor's
    call), ``pct_to_action`` (signed % from current_price to action_price —
    negative on a BUY row, positive on a SELL row, so sorting by it surfaces
    tickers closest to their next threshold event), ``recent_events``
    (every event in the trailing window, oldest first), and — when
    ``buy_expiry_days`` is set — ``open_buys`` / ``expired_buys`` /
    ``n_open_buys`` (every unresolved BUY signal with its own +N% target and
    expiry clock; see ``buy_signal_status``).
    """
    out = {
        "n_up": 0,
        "n_down": 0,
        "n_events": 0,
        "up_legs_per_year": 0.0,
        "net_legs_per_year": 0.0,
        "dips_resolved": 0,
        "dips_deepened": 0,
        "recovery_rate": None,
        "avg_days_to_recover": None,
        "net_dips_per_year": 0.0,
        "thin_history": True,
        "short_history": False,
        "span_years": 0.0,
        "net_return_pct": 0.0,
        "cagr_pct": 0.0,
        "max_drawdown_pct": 0.0,
        "trend_growth_pct": None,
        "trend_price": None,
        "vs_trend_pct": None,
        "max_run_up_pct": 0.0,
        "recent_run_up_pct": 0.0,
        "parabolic": False,
        "max_down_streak": 0,
        "deep_down_runs": 0,
        "chained_dips": False,
        "trend_positive": False,
        "current_streak": 0,
        "last_event_date": None,
        "current_price": 0.0,
        "action_side": None,
        "action_price": None,
        "pct_to_action": None,
        "recent_events": [],
        "open_buys": [],
        "expired_buys": [],
        "n_open_buys": 0,
    }

    if prices is None or len(prices) < 2:
        return out

    prices = prices.reset_index(drop=True).copy()
    prices["date"] = pd.to_datetime(prices["date"], format="mixed", dayfirst=False)
    # NaN closes (half-formed Yahoo bars, stale caches) would poison every stat.
    prices = prices.dropna(subset=["close"]).reset_index(drop=True)
    if len(prices) < 2:
        return out
    as_of = as_of or prices["date"].iloc[-1].date()

    events = find_threshold_events(prices, threshold_pct)
    ev = events[events["direction"].isin(["up", "down"])].reset_index(drop=True)

    n_up = int((ev["direction"] == "up").sum())
    n_down = int((ev["direction"] == "down").sum())
    out.update(n_up=n_up, n_down=n_down, n_events=n_up + n_down,
               thin_history=bool(n_up + n_down < min_events))

    close = prices["close"].to_numpy(dtype=float)
    out["current_price"] = round(float(close[-1]), 4)
    net_return = float((close[-1] - close[0]) / close[0])
    out["net_return_pct"] = round(net_return * 100, 2)

    span_days = (prices["date"].iloc[-1] - prices["date"].iloc[0]).days
    span_years = span_days / _DAYS_PER_YEAR
    out["span_years"] = round(span_years, 2)
    out["short_history"] = bool(
        min_history_years is not None and span_years < min_history_years)
    if span_years > _EPS:
        out["up_legs_per_year"] = round(n_up / span_years, 2)
        out["net_legs_per_year"] = round((n_up - n_down) / span_years, 2)

    cagr, max_dd = _cagr_and_max_drawdown(close, span_days)
    out["cagr_pct"] = round(cagr * 100, 2)
    out["max_drawdown_pct"] = round(max_dd * 100, 2)
    out["trend_positive"] = bool(net_return > 0)

    trend = fit_growth_trend(prices["date"], close)
    if trend is not None:
        # Rounded to 6dp, not the site's 1-2dp display: the chart computes
        # this same fit client-side and displays the unrounded value, so
        # storing at 2dp here would double-round roughly 5% of rows across a
        # display boundary (e.g. 4.995 -> "5.0" here but "4.9" on the chart).
        out.update({k: round(v, 6) for k, v in trend.items()})

    run_up = _run_up_series(prices, parabolic_window_days)
    if len(run_up):
        out["max_run_up_pct"] = round(float(run_up.max()), 2)
    # The flag only looks at recent spikes: an episode older than the recency
    # window stays on the record (max_run_up_pct) but no longer demotes.
    recent_cutoff = pd.Timestamp(as_of) - timedelta(days=parabolic_recency_days)
    recent = run_up[run_up.index >= recent_cutoff]
    if len(recent):
        out["recent_run_up_pct"] = round(float(recent.max()), 2)
    out["parabolic"] = bool(out["recent_run_up_pct"] >= parabolic_max_run_up_pct)

    if len(ev):
        dirs = ev["direction"].tolist()

        resolved = sum(1 for a, b in zip(dirs, dirs[1:])
                       if a == "down" and b == "up")
        deepened = sum(1 for a, b in zip(dirs, dirs[1:])
                       if a == "down" and b == "down")
        out["dips_resolved"] = resolved
        out["dips_deepened"] = deepened
        if resolved + deepened:
            out["recovery_rate"] = round(resolved / (resolved + deepened), 3)
        if span_years > _EPS:
            out["net_dips_per_year"] = round((resolved - deepened) / span_years, 2)

        # How long a resolved dip keeps capital underwater: calendar days
        # from each -N% leg to the +N% leg right after it. Context only — not
        # part of the rank (net_legs_per_year counts legs, not their speed).
        dates = ev["date"].tolist()
        recover_days = [(dates[i + 1] - dates[i]).days
                        for i in range(len(dirs) - 1)
                        if dirs[i] == "down" and dirs[i + 1] == "up"]
        if recover_days:
            out["avg_days_to_recover"] = round(float(np.mean(recover_days)), 1)

        run_lengths, run = [], 0
        for d in dirs:
            if d == "down":
                run += 1
            elif run:
                run_lengths.append(run)
                run = 0
        if run:
            run_lengths.append(run)
        out["max_down_streak"] = max(run_lengths, default=0)
        out["deep_down_runs"] = sum(
            1 for r in run_lengths if r >= chained_deep_run_len)
        out["chained_dips"] = bool(
            out["max_down_streak"] >= chained_max_down_streak
            or out["deep_down_runs"] >= chained_deep_run_count)

        last_dir = dirs[-1]
        streak = 0
        for d in reversed(dirs):
            if d == last_dir:
                streak += 1
            else:
                break
        out["current_streak"] = streak if last_dir == "up" else -streak

        last = ev.iloc[-1]
        out["last_event_date"] = last["date"].strftime("%Y-%m-%d")
        anchor_price = float(last["price"])

        # The next price level that would print a threshold event: after a
        # down leg (anchor at 100) the next event is an up leg at >= 110;
        # after an up leg (anchor at 110) the next event is a down leg at
        # <= 99. Not a recommendation — just the level to compare against
        # current_price.
        if last_dir == "down":
            out["action_side"] = SIGNAL_SELL
            out["action_price"] = round(anchor_price * (1 + threshold_pct / 100), 4)
        else:
            out["action_side"] = SIGNAL_BUY
            out["action_price"] = round(anchor_price * (1 - threshold_pct / 100), 4)

        # How far current_price sits from action_price, signed so it always
        # reads as "price must move this much to trigger": negative on a BUY
        # row (price needs to fall), positive on a SELL row (price needs to
        # rise). Sorting by this surfaces tickers closest to their next
        # threshold event.
        out["pct_to_action"] = round(
            (out["action_price"] - out["current_price"]) / out["current_price"] * 100, 2)

    window_start = as_of - timedelta(days=recent_window_days)
    in_window = ev[(ev["date"].dt.date > window_start) & (ev["date"].dt.date <= as_of)]
    out["recent_events"] = [
        {"date": d.strftime("%Y-%m-%d"), "direction": dirn}
        for d, dirn in zip(in_window["date"], in_window["direction"])
    ]

    if buy_expiry_days:
        out.update(buy_signal_status(prices, ev, threshold_pct, buy_expiry_days,
                                     as_of, recent_window_days))
        out["n_open_buys"] = len(out["open_buys"])
    return out
