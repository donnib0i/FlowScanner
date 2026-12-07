"""
edge_live.py — today's tickers that fire a KEPT signal.

Runs the universe through the same production row builder the audit replayed
(`_process_ticker` + `signal_audit.bar_extras`) and keeps only signals that
cleared the bar in data/signal_evidence.json. Each signal was measured on
COMPLETED daily bars, so a partial in-session bar is dropped: the view always
reads "from the last close", which is what a pre-market plan needs.
"""
from __future__ import annotations

from typing import Dict, List, Optional

import pandas as pd

from core.signal_rank import SIGNALS, firing, ranked_evidence


def _completed(hist: pd.DataFrame, today, market_open: bool) -> pd.DataFrame:
    h = hist.dropna(subset=["Open", "High", "Low", "Close"])
    if market_open and len(h) and h.index[-1].date() == today:
        h = h.iloc[:-1]
    return h


def build_rows(hists: Dict[str, pd.DataFrame], vix: Optional[float], today,
               market_open: bool, spy_chg: float = 0.0) -> List[Dict]:
    """Pure: per-ticker history -> production rows with the audit's extras."""
    from core.pipeline import _process_ticker
    from core.signal_audit import bar_extras
    rows = []
    for t, h in hists.items():
        h = _completed(h, today, market_open)
        if len(h) < 30:
            continue
        r = _process_ticker(t, h, spy_chg=spy_chg)
        if not r:
            continue
        r.update(bar_extras(h))
        r["vix"] = vix if vix and vix > 0 else None
        r["as_of"] = h.index[-1].strftime("%Y-%m-%d")
        rows.append(r)
    return rows


def edge_board(rows: List[Dict], ranked: Dict, per_signal: int = 12) -> Dict:
    """Group rows under each kept signal. Pure, so it is testable."""
    kept = ranked.get("kept", [])
    ids = [k["id"] for k in kept]
    board = {sid: [] for sid in ids}
    for r in rows:
        for f in firing(r, ids):
            board[f["id"]].append({
                "ticker": r["ticker"], "call": f["call"],
                "price": round(float(r.get("price") or 0), 2),
                "change_pct": round(float(r.get("change_pct") or 0), 2),
                "rel_vol": round(float(r.get("rel_vol") or 0), 2),
                "range_ratio": round(float(r.get("range_ratio0") or 0), 2),
                "exp_move_pct": r.get("expected_move_pct"),
            })
    # Most extreme first: the bigger today's range/volume, the stronger the read.
    for sid in board:
        board[sid].sort(key=lambda x: (-(x["range_ratio"] or 0), -(x["rel_vol"] or 0)))
        board[sid] = board[sid][:per_signal]
    as_of = max((r.get("as_of") for r in rows if r.get("as_of")), default=None)
    # The index line: Dante trades SPX/QQQ 0DTE, so every card says whether the
    # index itself fires, firing or not, instead of burying it among stocks.
    idx_rows = {r["ticker"]: r for r in rows if r.get("ticker") in ("SPY", "QQQ")}
    cards = []
    for k in kept:
        index = []
        for t in ("SPY", "QQQ"):
            r = idx_rows.get(t)
            if not r:
                continue
            call = (firing(r, [k["id"]]) or [{}])[0].get("call")
            index.append({"ticker": t, "firing": bool(call),
                          "rel_vol": round(float(r.get("rel_vol") or 0), 2),
                          "range_ratio": round(float(r.get("range_ratio0") or 0), 2)})
        cards.append({
            "id": k["id"], "label": k["label"], "kind": k["kind"],
            "claim": k.get("claim"), "accuracy": k["accuracy"],
            "stats": k["stats"], "index_stats": k.get("index_stats"),
            "tickers": board.get(k["id"], []),
            "index": index,
        })
    return {"as_of": as_of, "cards": cards,
            "demoted": [{"id": d["id"], "label": d["label"], "tab": d.get("tab"),
                         "verdict": d["verdict"], "reason": d.get("reason") or d.get("why"),
                         "accuracy": d["accuracy"]} for d in ranked.get("demoted", [])],
            "meta": ranked.get("meta", {})}


def scan_edge(tickers: List[str]) -> Dict:
    """Network: fetch 1y of bars + VIX, build the board."""
    from core.market_calendar import exchange_today, is_market_open
    from core.market_data import (_extract_ticker_hist, _fetch_batch_history,
                                  _get_spy_change, fetch_vix)
    ranked = ranked_evidence()
    if not ranked.get("kept"):
        return edge_board([], ranked)
    dl = list(dict.fromkeys(list(tickers) + ["SPY", "QQQ"]))
    batch = _fetch_batch_history(dl, period="1y")
    hists = {}
    for t in dl:
        try:
            h = _extract_ticker_hist(batch, t)
        except Exception:
            continue
        if h is not None and not h.empty:
            hists[t] = h
    try:
        vix = fetch_vix()
    except Exception:
        vix = None
    rows = build_rows(hists, vix, exchange_today(), is_market_open(),
                      spy_chg=_get_spy_change(batch))
    return edge_board(rows, ranked)


__all__ = ["build_rows", "edge_board", "scan_edge", "SIGNALS"]
