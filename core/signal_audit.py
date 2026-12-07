#!/usr/bin/env python3
"""
signal_audit.py — does each scanner signal actually predict anything?

Replays years of free daily bars (yfinance) through the PRODUCTION scan code —
`core.pipeline._process_ticker`, `get_forward_direction`, `find_sector_laggards`
— one session at a time, using only data up to that session's close. Each
signal in `core.signal_rank.SIGNALS` is then scored against what happened next,
versus that ticker's own base rate, with date-clustered significance and an
out-of-sample split. Results go to data/signal_evidence.json, which the EDGE
view reads.

    python3 core/signal_audit.py                  # ~200 tickers, 8 years
    python3 core/signal_audit.py --years 3 --tickers SPY QQQ NVDA

HONEST LIMITS (also written into the evidence file)
  * Survivorship: the universe is today's names. Delisted losers are missing.
    The per-ticker base rate absorbs most of the upward bias, not all of it.
  * Daily bars only. Same-day "intraday" signals use the open and the close;
    nothing finer. Fills, spreads and option P&L are NOT modelled — a hit rate
    over base is a necessary condition for an options edge, not proof of one.
  * The live gap flag also requires the gap to be unfilled so far; at the open
    that is unknowable, so same-day gap tests use the raw open-vs-prior-close
    gap only.
  * The scan grade's +20 for a live contract cannot be replayed (no historical
    chains), so "grade A/B" here is the grade without that bonus.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from core.signal_rank import EVIDENCE_PATH, KEEP_RULES, SIGNALS, UNMEASURED, evaluate  # noqa: E402

# Leveraged / inverse / volatility products double-count the same exposure and
# have decaying price paths; leave them out of a signal study.
_SKIP = {"MDY", "VXX", "UVXY", "SVXY", "TQQQ", "SOXL", "UPRO", "SPXL", "TNA", "LABU",
         "TECL", "FNGU", "SQQQ", "SOXS", "SPXS", "TZA", "LABD", "TECS", "FNGD", "SDOW"}

WARMUP = 252


def bar_extras(hist: pd.DataFrame) -> Dict:
    """Fields the signal table needs that _process_ticker does not return.

    Computed from bars up to and including the last row, so it is safe both in
    the replay and on a live scan.
    """
    h = hist.dropna(subset=["Open", "High", "Low", "Close"])
    if len(h) < 21:
        return {}
    o, hi, lo, c = (h[k].values.astype(float) for k in ("Open", "High", "Low", "Close"))
    rng = (hi - lo) / c
    atr20 = float(np.mean(rng[-21:-1])) if len(rng) >= 21 else float("nan")
    inside = hi[-1] < hi[-2] and lo[-1] > lo[-2]
    prev_inside = hi[-2] < hi[-3] and lo[-2] > lo[-3]
    return {
        "oc_ret": float(c[-1] / o[-1] - 1) if o[-1] > 0 else None,
        "trend5": float(c[-1] / c[-6] - 1) if len(c) >= 6 and c[-6] > 0 else None,
        "range_ratio0": float(rng[-1] / atr20) if atr20 and atr20 > 0 else None,
        "atr20": atr20,
        "double_inside": bool(inside and prev_inside),
    }


def _replay_ticker(args):
    """Worker: one ticker's full history -> list of compact rows."""
    ticker, hist, spy_chg = args
    from core.pipeline import _process_ticker
    out = []
    o, hi, lo, c = (hist[k].values.astype(float) for k in ("Open", "High", "Low", "Close"))
    dates = [d.strftime("%Y-%m-%d") for d in hist.index]
    n = len(hist)
    for i in range(WARMUP, n - 1):
        window = hist.iloc[i - WARMUP + 1:i + 1]
        r = _process_ticker(ticker, window, spy_chg=spy_chg.get(dates[i], 0.0))
        if not r:
            continue
        ex = bar_extras(window)
        if not ex:
            continue
        r.update(ex)
        # outcomes — never read by any predicate
        r["_date"] = dates[i]
        r["_ret1"] = c[i + 1] / c[i] - 1
        r["_oc0"] = c[i] / o[i] - 1 if o[i] > 0 else 0.0
        r["_rr1"] = ((hi[i + 1] - lo[i + 1]) / c[i]) / ex["atr20"] if ex["atr20"] > 0 else None
        # drop heavy fields to keep the parent's memory sane
        for k in ("levels", "unfilled_gaps", "iv_rank_data"):
            r.pop(k, None)
        out.append(r)
    return ticker, out


def _download(tickers: List[str], years: int) -> Dict[str, pd.DataFrame]:
    import yfinance as yf
    data = yf.download(tickers, period=f"{years}y", interval="1d", auto_adjust=True,
                       progress=False, group_by="ticker", threads=True)
    out = {}
    for t in tickers:
        try:
            h = data[t].dropna(subset=["Close"]) if len(tickers) > 1 else data.dropna(subset=["Close"])
        except Exception:
            continue
        if len(h) > WARMUP + 20:
            out[t] = h
    return out


def _sector_frame(etf_hist: Dict[str, pd.DataFrame], spy: pd.DataFrame) -> Dict[str, Dict]:
    """date -> sector_data, mirroring core.sectors.scan_sectors math per day."""
    from core.constants import SECTOR_ETFS
    from core.technicals import classify_breakout
    spy_chg = (spy["Close"].pct_change() * 100).to_dict()
    per_date: Dict[str, Dict] = defaultdict(dict)
    for name, etf in SECTOR_ETFS.items():
        h = etf_hist.get(etf)
        if h is None:
            continue
        c, v = h["Close"], h["Volume"]
        chg = c.pct_change() * 100
        avgv = v.shift(1).rolling(10).mean()
        relv = v / avgv
        mom3 = (c / c.shift(3) - 1) * 100
        for ts in h.index[4:]:
            ch, rv, m3 = chg.get(ts), relv.get(ts), mom3.get(ts)
            if any(x is None or (isinstance(x, float) and math.isnan(x)) for x in (ch, rv, m3)):
                continue
            strength = ch * 2.0 + (rv - 1.0) * 0.5 + m3 * 0.3
            sc = spy_chg.get(ts, 0.0)
            sc = 0.0 if sc is None or (isinstance(sc, float) and math.isnan(sc)) else sc
            rs, bk = classify_breakout(ch, sc, rv)
            per_date[ts.strftime("%Y-%m-%d")][name] = {
                "etf": etf, "change_pct": ch, "rel_vol": rv, "mom_3d": m3,
                "strength": strength, "bias": "up" if strength >= 0 else "down",
                "rs_vs_spy": rs, "breakout": bk}
    return per_date


def run(tickers: List[str], years: int, workers: int) -> Dict:
    from core.constants import SECTOR_ETFS
    from core.pipeline import get_forward_direction
    from core.sectors import find_sector_laggards

    t0 = time.time()
    etfs = list(SECTOR_ETFS.values())
    need = sorted(set(tickers) | set(etfs) | {"SPY", "^VIX"})
    print(f"downloading {len(need)} symbols, {years}y daily ...", flush=True)
    hists = _download(need, years)
    spy = hists["SPY"]
    spy_chg = {d.strftime("%Y-%m-%d"): v for d, v in (spy["Close"].pct_change() * 100).items()
               if not math.isnan(v)}
    vix = {d.strftime("%Y-%m-%d"): float(v) for d, v in hists["^VIX"]["Close"].items()} \
        if "^VIX" in hists else {}
    sectors = _sector_frame(hists, spy)
    todo = [t for t in tickers if t in hists]
    missing = [t for t in tickers if t not in hists]
    print(f"replaying {len(todo)} tickers through _process_ticker "
          f"({len(missing)} had no usable history) ...", flush=True)

    rows: List[Dict] = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for k, (t, out) in enumerate(ex.map(_replay_ticker,
                                            [(t, hists[t], spy_chg) for t in todo])):
            rows.extend(out)
            if (k + 1) % 20 == 0:
                print(f"  {k + 1}/{len(todo)} tickers, {len(rows):,} rows, "
                      f"{time.time() - t0:.0f}s", flush=True)

    # Per-date context: forward direction (needs sector_data), laggards, VIX.
    by_date: Dict[str, List[Dict]] = defaultdict(list)
    for r in rows:
        by_date[r["_date"]].append(r)
    for d, rs in by_date.items():
        sd = sectors.get(d, {})
        for r in rs:
            r["direction"] = get_forward_direction(r, sd)
            r["vix"] = vix.get(d)
        find_sector_laggards(rs, sd)

    # Per-ticker base rates for each outcome.
    base = defaultdict(lambda: {"up": 0, "dn": 0, "oc_up": 0, "oc_dn": 0, "big": 0, "n": 0, "nbig": 0})
    for r in rows:
        b = base[r["ticker"]]
        b["n"] += 1
        b["up"] += r["_ret1"] > 0
        b["dn"] += r["_ret1"] < 0
        b["oc_up"] += r["_oc0"] > 0
        b["oc_dn"] += r["_oc0"] < 0
        if r["_rr1"] is not None:
            b["nbig"] += 1
            b["big"] += r["_rr1"] > 1.0

    def score(sid: str, subset=None) -> Optional[Dict]:
        d = SIGNALS[sid]
        hits, bases, dates = [], [], []
        for r in rows if subset is None else subset:
            try:
                call = d["pred"](r)
            except Exception:
                call = None
            if not call:
                continue
            b = base[r["ticker"]]
            if d["kind"] == "direction":
                ret = r["_ret1"]
                hits.append(1 if (ret > 0 if call == "up" else ret < 0) else 0)
                bases.append((b["up"] if call == "up" else b["dn"]) / b["n"])
            elif d["kind"] == "intraday":
                ret = r["_oc0"]
                hits.append(1 if (ret > 0 if call == "up" else ret < 0) else 0)
                bases.append((b["oc_up"] if call == "up" else b["oc_dn"]) / b["n"])
            else:
                if r["_rr1"] is None or not b["nbig"]:
                    continue
                hits.append(1 if r["_rr1"] > 1.0 else 0)
                bases.append(b["big"] / b["nbig"])
            dates.append(r["_date"])
        return evaluate(hits, bases, dates) if hits else None

    idx_rows = [r for r in rows if r["ticker"] in ("SPY", "QQQ")]
    signals = []
    for sid, d in SIGNALS.items():
        st = score(sid)
        sti = score(sid, idx_rows)
        signals.append({"id": sid, "label": d["label"], "kind": d["kind"], "tab": d["tab"],
                        "claim": d["claim"], "stats": st, "index_stats": sti})
        if st:
            print(f"  {sid:24s} n={st['n']:>7,} hit={st['hit']*100:5.1f} base={st['base']*100:5.1f} "
                  f"edge={st['edge_pts']:+5.1f} t={st['t']:+5.1f} oos={st['oos_edge_pts'] if st['oos_edge_pts'] is None else round(st['oos_edge_pts'],1)}")
        else:
            print(f"  {sid:24s} never fired")
    for uid, u in UNMEASURED.items():
        signals.append({"id": uid, "label": u["label"], "kind": "unmeasured", "tab": u["tab"],
                        "claim": u["claim"], "why": u["why"], "stats": None})

    dates_all = sorted(by_date)
    return {
        "meta": {
            "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": "yfinance daily bars, auto-adjusted",
            "tickers": len(todo), "rows": len(rows),
            "first_date": dates_all[0] if dates_all else None,
            "last_date": dates_all[-1] if dates_all else None,
            "years": years, "rules": KEEP_RULES,
            "missing_tickers": missing,
            "limits": [
                "Survivorship: universe is today's names.",
                "Daily bars only; no fills, spreads or option P&L modelled.",
                "Same-day gap tests use the raw open gap (the live 'unfilled' check needs the future).",
                "Grade A/B excludes the +20 live-contract bonus (no historical chains).",
            ],
            "runtime_s": round(time.time() - t0),
        },
        "signals": signals,
    }


def _clean(o):
    if isinstance(o, float):
        return None if math.isnan(o) or math.isinf(o) else round(o, 5)
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_clean(v) for v in o]
    return o


def main():
    from core.constants import UNIVERSE
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--years", type=int, default=8)
    ap.add_argument("--tickers", nargs="*")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--out", default=EVIDENCE_PATH)
    a = ap.parse_args()
    tickers = a.tickers or [t for t in UNIVERSE if t not in _SKIP and not t.startswith("^")
                            and t != "SPX"]
    ev = _clean(run(tickers, a.years, a.workers))
    with open(a.out, "w") as fh:
        json.dump(ev, fh, indent=1)
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
