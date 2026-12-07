# Signal audit — which scanner signals actually predict

Run: 2026-12-06. Source: `core/signal_audit.py` → `data/signal_evidence.json`.
Re-run: `python3 core/signal_audit.py` (~30 min, 197 tickers, 8y of yfinance daily bars).

## TL;DR

- **No directional signal beats its base rate.** That includes the scan's up/down arrow, every S/A/B/C
  setup tier, RSI, VWAP reclaim, support, gap magnet, sector laggard, the dark-pool proxy, and the
  same-day gap fade/fill. Across 311k ticker-days the scan arrow hit 49.2% against a 49.8% base.
- **Two signals are real, and both predict move size, not direction:**
  a 1.4x+ volume day, or a 1.5x-ATR day, is followed by a bigger-than-usual next day.
  On SPY/QQQ alone: 76% and 73% vs a 42% base.
- **Inside days predict a *smaller* next day.** That's significant, and the opposite of what the scanner claims.
- The old "S tier: 85–90% win rate" combos came from one 60-day window with n≈10. On 8 years they
  are 49.5% (BK+GU+HV+TR, n=2,747) and 45.7% (BK+GD+HV+TR, n=1,734).

For 0DTE: use the kept signals to decide **whether** a day is worth trading and how much movement to
plan for. They say nothing about which side to take.

## Method

1. **Same code as production.** Each session is replayed through `core.pipeline._process_ticker`,
   `get_forward_direction` and `find_sector_laggards`, using only bars up to that close. Signal
   predicates live in one table (`core/signal_rank.SIGNALS`) that both the audit and the live EDGE
   view use, so the number on a card is measured on the exact rule that fires it.
2. **Outcomes.**
   - Direction signals: next-day close-to-close direction.
   - Same-day gap signals: that day's open-to-close, using only the gap known at the open.
   - Move signals: next-day high-low range > the ticker's prior 20-day average range.
3. **Base rate.** Each ticker's own unconditional rate for the same outcome. Stocks drift up, so a
   flat 50% would hand every bullish signal free points.
4. **Significance.** Standard errors are clustered by date, because one market day moves every
   ticker together.
5. **Keep rule** (`KEEP_RULES`): n ≥ 300 events, ≥ 100 sessions, clustered t ≥ 2.5, edge ≥ 1 pt,
   and the edge still positive in the last 30% of sessions (out of sample). t ≥ 2.5 rather than 2,
   because ~35 signals were screened.

Sample: 197 tickers (today's universe minus leveraged/inverse/vol ETFs), 2019-12-06 → 2026-12-03,
311,213 ticker-days, 1,757 sessions. Six tickers had no usable history (BITF, CFLT, APLS, FOLD, WBD, EA).

## Ranking

"Hit / base" is percent. t is clustered by date. OOS = edge in points over the held-out last 30% of sessions.

### Kept (main EDGE view)

| # | Signal | Claim | Hit / base | n (sessions) | Edge | t | OOS | SPY/QQQ only |
|---|---|---|---|---|---|---|---|---|
| 1 | Volume 1.4x+ → bigger day next | heavy-volume day → bigger next range | 63.4 / 41.0 | 45,141 (1,756) | +22.4 | 36.5 | +22.4 | 76.1 / 42.1, n=418 |
| 2 | Wide-range day (1.5x ATR) → bigger day next | volatility clusters | 65.9 / 41.1 | 38,490 (1,744) | +24.8 | 34.9 | +24.2 | 73.3 / 42.1, n=514 |

The two overlap: a heavy-volume day is usually a wide-range day too. Treat them as one "big day
coming" read, not two independent confirmations. Part of the effect is earnings and news
follow-through.

### Demoted (code kept, moved under More)

| Signal (app tab) | Claim | Hit / base | n | Edge | t | OOS | Why demoted |
|---|---|---|---|---|---|---|---|
| VIX 20+ → SPY/QQQ bigger day (topbar) | high VIX → bigger index range | 45.4 / 42.1 | 1,440 | +3.3 | 1.9 | +4.7 | t < 2.5. Range is measured vs ATR, which already prices in VIX |
| Gap down 0.5%+ fills, same day (scan) | gap down closes green | 49.7 / 48.7 | 91,722 | +1.0 | 1.3 | +1.9 | not distinguishable. SPY/QQQ: 53.3 / 54.1 (worse) |
| Gap up 0.5%+ fades, same day (scan) | gap up closes red | 51.3 / 50.5 | 104,900 | +0.7 | 1.0 | +1.0 | not distinguishable. SPY/QQQ: 43.0 / 45.8 |
| Gap follows through, same day (scan) | gap keeps going | 48.7 / 49.4 | 196,622 | -0.7 | -1.5 | -1.3 | not distinguishable |
| RSI < 30 bounce (scan) | oversold → up | 50.1 / 49.1 | 37,789 | +1.0 | 1.0 | +1.8 | not distinguishable |
| RSI > 70 fade (scan) | overbought → down | 49.6 / 48.8 | 45,936 | +0.8 | 1.1 | +1.2 | not distinguishable |
| Setup HV+GU_FADE, tier B (scan) | fade the gap | 51.5 / 49.9 | 845 | +1.6 | 0.8 | +1.2 | not distinguishable |
| Setup GD, tier C (scan) | gap down → up | 50.0 / 49.6 | 25,399 | +0.4 | 0.5 | +0.1 | not distinguishable |
| Setup ID, tier C (scan) | inside day direction | 49.9 / 49.8 | 33,148 | +0.1 | 0.2 | +0.2 | not distinguishable |
| VIX 25+ risk-off (intel) | index falls | 45.9 / 44.7 | 712 | +1.2 | 0.5 | +4.9 | not distinguishable |
| Open gap within 3%, magnet (scan) | price moves to gap | 49.4 / 49.5 | 150,105 | -0.0 | -0.2 | +0.5 | not distinguishable |
| Setup BK+GU, tier A (scan) | breakout + gap up → up | 49.9 / 50.1 | 10,726 | -0.2 | -0.2 | +1.7 | not distinguishable (claimed 75.9%) |
| Setup BK+GU+HV+TR, tier S (scan) | — | 49.5 / 49.8 | 2,747 | -0.3 | -0.3 | -0.8 | not distinguishable (claimed 85%) |
| Dark-pool proxy (intel) | stealth accumulation/distribution | 49.2 / 49.4 | 56,436 | -0.2 | -0.3 | -0.5 | not distinguishable |
| 20-day VWAP reclaim (scan) | → up | 49.7 / 50.0 | 18,326 | -0.3 | -0.4 | -0.4 | not distinguishable |
| Near strong support (scan) | bounce | 50.1 / 50.3 | 133,761 | -0.2 | -0.4 | -0.2 | not distinguishable |
| Sector laggard catch-up (sectors) | lagger catches up | 49.3 / 49.6 | 64,038 | -0.3 | -0.5 | +0.4 | not distinguishable |
| Setup HV+ID, tier A (scan) | — | 48.7 / 49.5 | 2,676 | -0.8 | -0.7 | -1.6 | not distinguishable |
| Setup quality 0.75+ (scan sort) | best setups call direction | 49.4 / 49.9 | 63,158 | -0.4 | -0.9 | -0.4 | not distinguishable |
| Setup HV+BK, tier B (scan) | — | 48.5 / 49.3 | 14,466 | -0.8 | -1.1 | -0.8 | not distinguishable |
| Grade A/B (scan) | — | 49.4 / 49.9 | 64,473 | -0.6 | -1.2 | -0.4 | not distinguishable |
| Setup BK, tier B (scan) | breakout continues | 48.8 / 49.7 | 13,034 | -0.9 | -1.2 | +0.5 | not distinguishable |
| Setup HV+GD, tier B (scan) | — | 48.1 / 49.5 | 7,051 | -1.4 | -1.2 | -1.3 | not distinguishable |
| Setup GU, tier B (scan) | gap up continues | 49.1 / 50.4 | 27,109 | -1.3 | -1.4 | +0.1 | not distinguishable |
| Scan direction arrow, any setup (scan) | the up/down on every row | 49.2 / 49.8 | 311,213 | -0.5 | -1.5 | -0.1 | not distinguishable |
| Setup HV_PURE, tier A (scan) | "Sharpe 4.94" | 48.1 / 49.6 | 8,914 | -1.4 | -1.6 | -1.3 | not distinguishable |
| Setup BK+GD+HV+TR, tier S (scan) | — | 45.7 / 49.0 | 1,734 | -3.3 | -1.8 | -10.0 | not distinguishable (claimed 90%) |
| Inside day → bigger day (scan) | compression → expansion | 38.2 / 41.0 | 35,824 | -2.8 | **-4.5** | -1.5 | **significantly worse**: inside days are followed by *smaller* days |
| Double inside → bigger day (scan) | sharper break | 34.2 / 40.9 | 1,836 | -6.8 | **-5.0** | -9.2 | **significantly worse**: same, stronger |

### Measured elsewhere (quoted, no new numbers)

| Signal (tab) | Evidence | Hit / base | n | Why demoted |
|---|---|---|---|---|
| Unusual CALL flow, vol ≥ 2x OI (flow) | vol-oi study, 572 tickers, Cboe chains from 2026-10-13. 3-day win | 43.9 / 49.9 | 1,466 events | only 25 sessions; leans *negative* |
| Unusual PUT flow, vol ≥ 2x OI (uoa) | same study, put "wins" when the stock falls | 54.1 / 50.0 | 1,291 events | only 25 sessions. **Re-check at 100+ sessions**: the one flow lean worth watching |
| Intraday 5-min volume spike (live FlowDeck) | `results/entrylag_59d_5m_20260828_125644.json`: NO_EDGE_AT_EMIT | 49.8 / 50.0 | 16,940 | t = -0.7 over 59 sessions; nothing to decay |

### Not measurable on free data

| Signal (tab) | Why |
|---|---|
| Dealer gamma (GEX walls/flip) | needs historical OI by strike. The vol-oi collector has 25 sessions, too few |
| Insider buying/selling (intel) | free EDGAR history exists but needs a bulk Form 4 pull; not done this pass |
| FRED macro regime score (intel) | needs a FRED key (none here). Its VIX piece is tested above |
| Market call/put premium bias bar (topbar) | needs historical per-print flow; no free source. Now shown only on the Flow tab |

## Older evidence, and why it was replaced

`results/backtest_60d_*.json` (Feb–Apr 2026, 80 tickers) is where the S/A/B/C tiers and "85–90%"
numbers came from. It's a single 60-day window, the rules were re-tuned on that same window across
runs (average return swung from -0.14% to +0.33% with identical configs), some cells had n=10, and
the comparison was against a flat 50%. Its option simulation lost money in every run (option win
rate 13–33%). The 8-year replay above supersedes it.

## Honest limits

- Survivorship: the universe is today's names. The per-ticker base rate absorbs most, not all, of the bias.
- Daily bars only. No fills, spreads or option P&L. Beating the base rate is necessary for an options edge, not proof of one.
- Live gap flags also require "unfilled so far", which is unknowable at the open, so same-day tests use the raw open gap.
- Grade A/B excludes the +20 live-contract bonus (no historical chains).
- Sector data per day mirrors `scan_sectors` math, with the average volume taken from the 10 prior days.
