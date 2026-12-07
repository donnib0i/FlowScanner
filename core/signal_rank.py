"""
signal_rank.py — which scanner signals have earned a place on the main view.

One table, SIGNALS, defines every signal the scanner can show as a predicate on
a production scan row (the dict `core.pipeline._process_ticker` returns, after
`apply_forward_directions` / `find_sector_laggards`). The audit
(`core/signal_audit.py`) replays history through those SAME predicates, and the
live EDGE view filters today's scan through them, so a measured hit rate and the
card that quotes it can never drift apart.

THE BAR A SIGNAL HAS TO CLEAR  (KEEP_RULES)
  * enough events (n) and enough distinct sessions — one market day moves every
    ticker together, so 400 rows from 3 days is 3 observations, not 400
  * beats its base rate with a date-clustered t >= 2.5. ~35 signals are tested;
    at t >= 2 about two would pass by luck alone, 2.5 cuts that to ~0.4
  * an edge of at least 1 point — anything smaller is eaten by the spread
  * the edge holds in the later 30% of sessions too (out of sample), not only in
    the period it was found

  Fail any one -> demoted (code kept, hidden under "More"). No measurement at all
  -> "unmeasured", also demoted: an untested claim is not shown as an edge.

THE BASE RATE
  A naive "50%" flatters every bullish signal, because stocks drift up: a
  ticker that closed green 53% of days hands an "up" signal 3 free points. The
  base for each event is that ticker's own unconditional rate for the same
  outcome over the same sample, so the edge is what the signal adds on top.
"""
from __future__ import annotations

import json
import math
import os
from typing import Callable, Dict, List, Optional, Sequence

EVIDENCE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "data", "signal_evidence.json")

KEEP_RULES = {
    "min_n": 300,          # events
    "min_dates": 100,      # distinct sessions
    "min_t": 2.5,          # date-clustered t vs base
    "min_edge_pts": 1.0,   # hit-rate points over base
    "oos_frac": 0.30,      # last 30% of sessions held out
}


# ─── Signal definitions ─────────────────────────────────────────────────────
# Each predicate takes a scan row and returns "up" / "down" (the call the
# scanner is making) or None (not firing). `kind`:
#   direction — outcome is next-day close-to-close direction
#   intraday  — outcome is the SAME day's open-to-close direction; inputs are
#               only what is known at the open (gap vs prior close)
#   move      — outcome is whether the next day's range beats the ticker's
#               typical (20-day average) range; direction-free, so it returns
#               "big" rather than up/down
def _dir(r):
    return r.get("direction") or None


def _combo(name):
    return lambda r: _dir(r) if r.get("signal_combo") == name else None


def _grade_no_contract(r) -> str:
    # The /api/scan grade, minus the +20 for a live contract (no history of
    # chains exists to replay that part).
    s = (r.get("setup_q") or 0) * 50 + (r.get("opt_score") or 0) * 0.30
    return "A" if s >= 75 else "B" if s >= 55 else "C" if s >= 35 else "D"


def _near_support(r):
    nl = r.get("near_level")
    if nl and nl.get("type") == "support" and abs(nl.get("dist_pct", 99)) < 2.0 \
            and nl.get("strength", 0) >= 3:
        return "up"
    return None


def _gap_magnet(r):
    g = r.get("nearest_gap")
    if g and abs(g.get("dist_pct", 99)) <= 3.0:
        return g.get("direction_to_fill")
    return None


def _darkpool(r):
    # data/finra_darkpool.py: vol >= 1.3x, score >= 15, direction = 5-day trend.
    rv = r.get("rel_vol") or 0
    oc = r.get("oc_ret")
    tr = r.get("trend5")
    if rv < 1.3 or oc is None or tr is None:
        return None
    score = min(100.0, max(0.0, (rv - 1.0) * 50.0 + max(0.0, 2.0 - abs(oc) * 100) * 10.0))
    if score < 15.0:
        return None
    return "up" if tr >= 0 else "down"


def _gap_sameday(sign):
    def f(r):
        g = r.get("gap_pct") or 0.0
        if sign > 0 and g >= 0.5:
            return "down"   # gap up -> fade toward prior close
        if sign < 0 and g <= -0.5:
            return "up"     # gap down -> fill toward prior close
        return None
    return f


def _gap_sameday_go(r):
    # The opposite claim, tested so the fade isn't the only option on the table:
    # a gap is followed through (gap up -> green day, gap down -> red day).
    g = r.get("gap_pct") or 0.0
    if g >= 0.5:
        return "up"
    if g <= -0.5:
        return "down"
    return None


def _big(pred):
    return lambda r: "big" if pred(r) else None


def _vix_high(r):
    v = r.get("vix")
    return "big" if v is not None and v >= 20 and r.get("ticker") in INDEX_TICKERS else None


def _vix_riskoff(r):
    v = r.get("vix")
    return "down" if v is not None and v >= 25 and r.get("ticker") in INDEX_TICKERS else None


INDEX_TICKERS = ("SPY", "QQQ")

# id -> (label shown to Dante, kind, predicate, where it lives in the app, what it claims)
SIGNALS: Dict[str, Dict] = {}


def _add(sid, label, kind, pred, tab, claim):
    SIGNALS[sid] = {"id": sid, "label": label, "kind": kind, "pred": pred,
                    "tab": tab, "claim": claim}


# SCAN tab — the direction arrow on every row, and the setup tiers
_add("fwd_direction", "Scan direction arrow (any setup)", "direction", _dir, "scan",
     "The up/down call shown on every scan row is right more often than not.")
for _c, _tier in (("BK+GU+HV+TR", "S"), ("BK+GD+HV+TR", "S"), ("BK+GU", "A"),
                  ("HV_PURE", "A"), ("HV+ID", "A"), ("HV+GD", "B"), ("HV+GU_FADE", "B"),
                  ("HV+BK", "B"), ("BK", "B"), ("GU", "B"), ("GD", "C"), ("ID", "C")):
    _add("combo_" + _c, f"Setup {_c} (tier {_tier})", "direction", _combo(_c), "scan",
         f"Tier-{_tier} combo; the scan's direction call is right more often than base.")
_add("setup_q_top", "Setup quality 0.75+", "direction",
     lambda r: _dir(r) if (r.get("setup_q") or 0) >= 0.75 else None, "scan",
     "Top setup-quality rows call direction better than base.")
_add("grade_ab", "Grade A/B setups", "direction",
     lambda r: _dir(r) if _grade_no_contract(r) in ("A", "B") else None, "scan",
     "A/B grades call direction better than base.")
_add("vwap_reclaim", "Reclaimed 20-day VWAP", "direction",
     lambda r: "up" if r.get("vwap_reclaim") else None, "scan",
     "Closing back above the 20-day volume-weighted average leads to an up day.")
_add("rsi_oversold", "RSI under 30 (bounce)", "direction",
     lambda r: "up" if (r.get("rsi14") or 50) < 30 else None, "scan",
     "Oversold names bounce next day.")
_add("rsi_overbought", "RSI over 70 (fade)", "direction",
     lambda r: "down" if (r.get("rsi14") or 50) > 70 else None, "scan",
     "Overbought names pull back next day.")
_add("near_support", "Sitting on strong support", "direction", _near_support, "scan",
     "Price within 2% above a 3+ strength support level bounces.")
_add("gap_magnet", "Open gap within 3% (magnet)", "direction", _gap_magnet, "scan",
     "Price moves toward a nearby unfilled gap.")
_add("laggard", "Sector laggard catch-up", "direction",
     lambda r: r.get("lag_direction") if r.get("is_laggard") else None, "sectors",
     "A name lagging a strongly moving sector catches up next day.")
# INTEL tab
_add("darkpool_proxy", "Dark-pool proxy (accumulation/distribution)", "direction", _darkpool,
     "intel", "High volume with little price change = stealth buying/selling in the trend's direction.")
_add("vix_riskoff", "VIX 25+ risk-off (SPY/QQQ down)", "direction", _vix_riskoff, "intel",
     "The macro regime's risk-off reading means the index falls next day.")
# Same-day, known at the open — the 0DTE questions
_add("gap_fill_sameday", "Gap down 0.5%+ fills (same day)", "intraday", _gap_sameday(-1), "scan",
     "A gap down at the open closes green (fills up) the same day.")
_add("gap_fade_sameday", "Gap up 0.5%+ fades (same day)", "intraday", _gap_sameday(+1), "scan",
     "A gap up at the open closes red (fades) the same day.")
_add("gap_go_sameday", "Gap 0.5%+ follows through (same day)", "intraday", _gap_sameday_go, "scan",
     "A gap at the open keeps going the same direction into the close.")
# Move size — for 0DTE, "is tomorrow a big day" matters as much as direction
_add("move_inside_day", "Inside day → bigger day next", "move",
     _big(lambda r: bool(r.get("inside_day"))), "scan",
     "Compression (inside day) is followed by a bigger-than-usual range.")
_add("move_double_inside", "Double inside → bigger day next", "move",
     _big(lambda r: bool(r.get("double_inside"))), "scan",
     "Two inside days coil tighter; the break is bigger.")
_add("move_high_vol", "Volume 1.4x+ → bigger day next", "move",
     _big(lambda r: bool(r.get("high_vol"))), "scan",
     "A heavy-volume day is followed by a bigger-than-usual range.")
_add("move_wide_range", "Wide-range day (1.5x ATR) → bigger day next", "move",
     _big(lambda r: (r.get("range_ratio0") or 0) >= 1.5), "scan",
     "Volatility clusters: a 1.5x-ATR day is followed by another big day.")
_add("move_vix_high", "VIX 20+ → SPY/QQQ bigger day next", "move", _vix_high, "topbar",
     "When VIX is 20+, the index's next range beats its usual range.")


# Signals that cannot be replayed on free history. Listed so the audit table and
# the More panel say so plainly instead of leaving them out.
UNMEASURED: Dict[str, Dict] = {
    "gex": {"label": "Dealer gamma (GEX walls / flip)", "tab": "gex",
            "claim": "Positive gamma pins price; walls act as support/resistance.",
            "why": "Needs historical open interest by strike. The vol-oi collector has 25 "
                   "sessions of chains — far too few to test a daily effect."},
    "insider": {"label": "Insider buying/selling (SEC Form 4)", "tab": "intel",
                "claim": "Insider buys lead to gains.",
                "why": "Free EDGAR history exists but needs a bulk Form 4 pull; not done in "
                       "this pass. The scanner shows only the last 30 days of filings."},
    "macro_regime": {"label": "FRED macro regime (risk-on/off score)", "tab": "intel",
                     "claim": "RISK-ON/RISK-OFF predicts market direction.",
                     "why": "Needs a FRED API key (none available here). Its VIX component is "
                            "tested on its own as 'VIX 25+ risk-off'."},
    "market_flow_bias": {"label": "Market call/put premium bias bar", "tab": "flow",
                         "claim": "More call premium than put premium = bullish day.",
                         "why": "Needs historical per-print options flow; no free source."},
}


# Signals measured by OTHER studies, quoted as they reported them (no new
# numbers). They run through the same verdict() as everything else.
EXTERNAL: Dict[str, Dict] = {
    "flow_calls_voloi": {
        "label": "Unusual CALL flow (volume 2x+ open interest)", "kind": "direction",
        "tab": "flow",
        "claim": "Big call volume vs open interest means the stock goes up.",
        "source": "vol-oi study, separate repo (Cboe chains, 572 tickers, "
                  "2026-10-13 onward). 3-day win, independent events.",
        "stats": {"n": 1466, "n_dates": 25, "hit": 0.439, "base": 0.499,
                  "edge_pts": -6.0, "t": None, "oos_edge_pts": None},
    },
    "flow_puts_voloi": {
        "label": "Unusual PUT flow (volume 2x+ open interest)", "kind": "direction",
        "tab": "uoa",
        "claim": "Big put volume vs open interest means the stock goes down.",
        "source": "Same vol-oi report. 'Win' = stock moved the put's way (down) over 3 days. "
                  "The one flow lean worth re-checking once the collector has 100+ sessions.",
        "stats": {"n": 1291, "n_dates": 25, "hit": 0.541, "base": 0.500,
                  "edge_pts": 4.0, "t": None, "oos_edge_pts": None},
    },
    "intraday_volume_spike": {
        "label": "Intraday volume spike (5-min, live FlowDeck)", "kind": "intraday",
        "tab": "flow",
        "claim": "A 1.5x+ volume spike on 5-min bars calls the next hour's direction.",
        "source": "results/entrylag_59d_5m_20260828_125644.json: verdict NO_EDGE_AT_EMIT, mean "
                  "signed return -0.0102% (t=-1.14) at lag 0, 40 tickers, 59 sessions.",
        "stats": {"n": 16940, "n_dates": 59, "hit": 0.4981, "base": 0.50,
                  "edge_pts": -0.19, "t": -0.72, "oos_edge_pts": None},
    },
}


# ─── Statistics ─────────────────────────────────────────────────────────────
def _norm_sf(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2.0))


def clustered_edge(hits: Sequence[float], bases: Sequence[float],
                   dates: Sequence[str]) -> Dict:
    """Hit rate vs base with a date-clustered standard error.

    Every event contributes excess e = hit - base. Events on the same date are
    summed before squaring (cluster-robust SE), because a market-wide move makes
    every same-day event win or lose together.
    """
    n = len(hits)
    if n == 0:
        return {"n": 0, "n_dates": 0, "hit": None, "base": None, "edge_pts": None,
                "t": None, "p": None}
    by_date: Dict[str, List[float]] = {}
    tot_e = 0.0
    for h, b, d in zip(hits, bases, dates):
        e = float(h) - float(b)
        acc = by_date.setdefault(d, [0.0, 0])
        acc[0] += e
        acc[1] += 1
        tot_e += e
    mean_e = tot_e / n
    # Cluster-robust variance of the mean: sum over dates of
    # (that date's summed residual)^2 / n^2, with the g/(g-1) correction.
    g = len(by_date)
    ss = 0.0
    for s, k in by_date.values():
        u = s - k * mean_e
        ss += u * u
    var = ss / (n * n)
    var *= g / (g - 1) if g > 1 else 1.0
    se = math.sqrt(var) if var > 0 else 0.0
    t = mean_e / se if se > 0 else 0.0
    hit = sum(hits) / n
    base = sum(bases) / n
    return {"n": n, "n_dates": g, "hit": hit, "base": base,
            "edge_pts": (hit - base) * 100.0, "t": t, "p": 2 * _norm_sf(abs(t))}


def split_by_date(dates: Sequence[str], oos_frac: float) -> str:
    """The first date of the held-out (last oos_frac of sessions) window."""
    uniq = sorted(set(dates))
    if not uniq:
        return ""
    k = int(len(uniq) * (1 - oos_frac))
    return uniq[min(k, len(uniq) - 1)]


def evaluate(hits, bases, dates, oos_frac: float = KEEP_RULES["oos_frac"]) -> Dict:
    """Full-sample stats plus the in-sample / out-of-sample split."""
    full = clustered_edge(hits, bases, dates)
    cut = split_by_date(dates, oos_frac)
    is_idx = [i for i, d in enumerate(dates) if d < cut]
    os_idx = [i for i, d in enumerate(dates) if d >= cut]
    ins = clustered_edge([hits[i] for i in is_idx], [bases[i] for i in is_idx],
                         [dates[i] for i in is_idx])
    oos = clustered_edge([hits[i] for i in os_idx], [bases[i] for i in os_idx],
                         [dates[i] for i in os_idx])
    full["is_edge_pts"] = ins["edge_pts"]
    full["oos_edge_pts"] = oos["edge_pts"]
    full["oos_n"] = oos["n"]
    full["oos_start"] = cut
    return full


def verdict(stats: Optional[Dict], rules: Dict = KEEP_RULES) -> Dict:
    """keep / demote / unmeasured, with the one reason that decided it."""
    if not stats or not stats.get("n"):
        return {"verdict": "unmeasured", "reason": "no measurement"}
    n, nd = stats["n"], stats.get("n_dates", 0)
    edge, t = stats.get("edge_pts") or 0.0, stats.get("t") or 0.0
    oos = stats.get("oos_edge_pts")
    if n < rules["min_n"]:
        return {"verdict": "demote", "reason": f"too few events (n={n} < {rules['min_n']})"}
    if nd < rules["min_dates"]:
        return {"verdict": "demote", "reason": f"too few sessions ({nd} < {rules['min_dates']})"}
    if edge < 0 and t <= -rules["min_t"]:
        return {"verdict": "demote", "reason": f"significantly WORSE than base ({edge:+.1f} pts, t={t:.1f})"}
    if t < rules["min_t"]:
        return {"verdict": "demote", "reason": f"not distinguishable from base (t={t:.1f} < {rules['min_t']})"}
    if edge < rules["min_edge_pts"]:
        return {"verdict": "demote", "reason": f"edge too small to trade ({edge:+.1f} pts)"}
    if oos is None or oos <= 0:
        return {"verdict": "demote", "reason": "edge vanished out of sample"}
    return {"verdict": "keep", "reason": f"{edge:+.1f} pts over base, t={t:.1f}, holds out of sample"}


def accuracy_label(stats: Dict) -> str:
    """'hit rate 58% vs 50% base, n=420' — the line printed under each card."""
    if not stats or not stats.get("n"):
        return "not measured"
    return (f"hit rate {stats['hit'] * 100:.0f}% vs {stats['base'] * 100:.0f}% base, "
            f"n={stats['n']:,}")


def rank(entries: List[Dict], rules: Dict = KEEP_RULES) -> Dict[str, List[Dict]]:
    """Split evidence entries into kept (best first) and demoted.

    Each entry is {"id", "label", "kind", "stats": {...}, ...}. Kept entries are
    ordered by t (strength of evidence), then by edge size.
    """
    kept, demoted = [], []
    for e in entries:
        v = verdict(e.get("stats"), rules)
        row = dict(e, **v)
        if v["verdict"] == "unmeasured" and e.get("why"):
            row["reason"] = e["why"]
        if e.get("source"):
            row["reason"] = f"{row['reason']}. Source: {e['source']}"
        row["accuracy"] = accuracy_label(e.get("stats") or {})
        (kept if v["verdict"] == "keep" else demoted).append(row)
    kept.sort(key=lambda r: (-(r["stats"].get("t") or 0), -(r["stats"].get("edge_pts") or 0)))
    demoted.sort(key=lambda r: (r["verdict"] != "demote", -((r.get("stats") or {}).get("t") or -99)))
    return {"kept": kept, "demoted": demoted}


def load_evidence(path: str = EVIDENCE_PATH) -> Optional[Dict]:
    try:
        with open(path) as fh:
            return json.load(fh)
    except Exception:
        return None


def ranked_evidence(path: str = EVIDENCE_PATH) -> Dict:
    """Evidence file -> {'kept', 'demoted', 'meta'}; empty lists if missing."""
    ev = load_evidence(path)
    if not ev:
        return {"kept": [], "demoted": [], "meta": {"missing": True}}
    entries = list(ev.get("signals", []))
    have = {e.get("id") for e in entries}
    for sid, x in EXTERNAL.items():
        if sid not in have:
            entries.append(dict(x, id=sid))
    out = rank(entries)
    out["meta"] = ev.get("meta", {})
    return out


def firing(row: Dict, signal_ids: Sequence[str]) -> List[Dict]:
    """Which of the given signals fire on one live scan row, with their call."""
    hits = []
    for sid in signal_ids:
        d = SIGNALS.get(sid)
        if not d:
            continue
        try:
            call = d["pred"](row)
        except Exception:
            call = None
        if call:
            hits.append({"id": sid, "call": call})
    return hits
