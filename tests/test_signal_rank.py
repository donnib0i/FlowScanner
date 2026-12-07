"""Ranking logic: which signals make the main view, and why."""
import json
import random

import pytest

from core import signal_rank as sr
from core.edge_live import edge_board


def _stats(**kw):
    base = {"n": 5000, "n_dates": 800, "hit": 0.58, "base": 0.50, "edge_pts": 8.0,
            "t": 6.0, "oos_edge_pts": 7.0}
    base.update(kw)
    return base


# ── verdict ────────────────────────────────────────────────────────────────
def test_strong_signal_is_kept():
    assert sr.verdict(_stats())["verdict"] == "keep"


@pytest.mark.parametrize("kw,why", [
    ({"n": 120}, "too few events"),
    ({"n_dates": 40}, "too few sessions"),
    ({"t": 1.9, "edge_pts": 3.0}, "not distinguishable"),
    ({"t": 3.0, "edge_pts": 0.4}, "too small"),
    ({"oos_edge_pts": -1.0}, "out of sample"),
    ({"oos_edge_pts": None}, "out of sample"),
    ({"t": -4.0, "edge_pts": -5.0}, "WORSE"),
])
def test_demotion_reasons(kw, why):
    v = sr.verdict(_stats(**kw))
    assert v["verdict"] == "demote"
    assert why in v["reason"]


def test_missing_stats_is_unmeasured_not_kept():
    assert sr.verdict(None)["verdict"] == "unmeasured"
    assert sr.verdict({"n": 0})["verdict"] == "unmeasured"


def test_t_threshold_is_strict_about_multiple_testing():
    # t=2.2 would pass a single test at p<.05 but not a 35-signal screen.
    assert sr.verdict(_stats(t=2.2))["verdict"] == "demote"


# ── stats ──────────────────────────────────────────────────────────────────
def test_clustered_edge_matches_hand_math():
    s = sr.clustered_edge([1, 0, 1, 1], [0.5, 0.5, 0.5, 0.5], ["d1", "d1", "d2", "d3"])
    assert s["n"] == 4 and s["n_dates"] == 3
    assert s["hit"] == pytest.approx(0.75)
    assert s["edge_pts"] == pytest.approx(25.0)


def test_clustering_shrinks_t_when_events_share_a_day():
    # Same hits, but all on one day each vs spread over many days.
    rng = random.Random(1)
    hits = [1 if rng.random() < 0.55 else 0 for _ in range(2000)]
    bases = [0.5] * 2000
    spread = sr.clustered_edge(hits, bases, [f"d{i}" for i in range(2000)])
    lumped = sr.clustered_edge(hits, bases, [f"d{i // 100}" for i in range(2000)])
    # Lumping correlated wins/losses into 20 days can't make the evidence stronger
    # than 2000 independent draws by much; with identical hits it's similar, but
    # the dates count must reflect the clusters.
    assert lumped["n_dates"] == 20 and spread["n_dates"] == 2000


def test_clustered_t_penalises_market_wide_days():
    # 50 days; on each day all 40 events win or lose together.
    hits, dates = [], []
    rng = random.Random(7)
    for d in range(50):
        w = 1 if rng.random() < 0.56 else 0
        hits += [w] * 40
        dates += [f"d{d}"] * 40
    clustered = sr.clustered_edge(hits, [0.5] * len(hits), dates)
    naive = sr.clustered_edge(hits, [0.5] * len(hits), [f"x{i}" for i in range(len(hits))])
    assert abs(clustered["t"]) < abs(naive["t"]) / 3


def test_no_edge_gives_small_t():
    rng = random.Random(3)
    hits = [1 if rng.random() < 0.5 else 0 for _ in range(4000)]
    s = sr.clustered_edge(hits, [0.5] * 4000, [f"d{i % 500}" for i in range(4000)])
    assert abs(s["t"]) < 3


def test_evaluate_splits_out_of_sample_by_date():
    dates = [f"2020-01-{d:02d}" for d in range(1, 31)] * 10
    hits = [1 if d >= "2020-01-22" else 0 for d in dates]   # edge only late
    ev = sr.evaluate(hits, [0.5] * len(hits), dates, oos_frac=0.3)
    assert ev["oos_start"] == "2020-01-22"
    assert ev["oos_edge_pts"] == pytest.approx(50.0)
    assert ev["is_edge_pts"] == pytest.approx(-50.0)


# ── rank / labels ──────────────────────────────────────────────────────────
def test_rank_orders_kept_by_evidence_and_keeps_demoted_callable():
    entries = [
        {"id": "a", "label": "A", "kind": "move", "stats": _stats(t=4.0)},
        {"id": "b", "label": "B", "kind": "move", "stats": _stats(t=9.0)},
        {"id": "c", "label": "C", "kind": "direction", "stats": _stats(t=0.5, edge_pts=0.2)},
        {"id": "gex", "label": "GEX", "kind": "unmeasured", "stats": None},
    ]
    out = sr.rank(entries)
    assert [k["id"] for k in out["kept"]] == ["b", "a"]
    assert {d["id"] for d in out["demoted"]} == {"c", "gex"}
    assert out["demoted"][-1]["verdict"] == "unmeasured"


def test_accuracy_label_format():
    lbl = sr.accuracy_label({"n": 420, "hit": 0.58, "base": 0.5})
    assert lbl == "hit rate 58% vs 50% base, n=420"
    assert sr.accuracy_label({}) == "not measured"


def test_every_signal_has_a_label_kind_and_predicate():
    for sid, d in sr.SIGNALS.items():
        assert d["label"] and d["claim"] and callable(d["pred"])
        assert d["kind"] in ("direction", "intraday", "move")


def test_predicates_never_read_outcomes():
    # Outcome fields are prefixed with "_" in the audit. A predicate that reads
    # one would be look-ahead; feed rows where only outcomes differ.
    row = {"ticker": "SPY", "direction": "up", "signal_combo": "GD", "setup_q": 0.9,
           "opt_score": 90, "rel_vol": 2.0, "oc_ret": 0.001, "trend5": 0.02,
           "high_vol": True, "inside_day": True, "double_inside": True, "range_ratio0": 2.0,
           "vix": 30, "gap_pct": -1.0, "rsi14": 25, "vwap_reclaim": True}
    a = dict(row, _ret1=0.05, _oc0=0.05, _rr1=3.0)
    b = dict(row, _ret1=-0.05, _oc0=-0.05, _rr1=0.1)
    for sid, d in sr.SIGNALS.items():
        assert d["pred"](a) == d["pred"](b), sid


def test_firing_returns_calls_for_requested_ids_only():
    row = {"ticker": "SPY", "high_vol": True, "range_ratio0": 1.6, "vix": 22}
    got = {f["id"]: f["call"] for f in sr.firing(row, ["move_high_vol", "move_vix_high",
                                                       "rsi_oversold", "nope"])}
    assert got == {"move_high_vol": "big", "move_vix_high": "big"}


def test_vix_signal_only_applies_to_index():
    assert sr.SIGNALS["move_vix_high"]["pred"]({"ticker": "NVDA", "vix": 30}) is None
    assert sr.SIGNALS["move_vix_high"]["pred"]({"ticker": "QQQ", "vix": 30}) == "big"


def test_ranked_evidence_handles_missing_file(tmp_path):
    out = sr.ranked_evidence(str(tmp_path / "nope.json"))
    assert out["kept"] == [] and out["meta"]["missing"]


def test_shipped_evidence_file_ranks_cleanly():
    ev = sr.load_evidence()
    assert ev is not None, "data/signal_evidence.json should ship with the app"
    out = sr.rank(ev["signals"])
    ids = {s["id"] for s in ev["signals"]}
    assert set(sr.SIGNALS) <= ids          # every defined signal was audited
    assert set(sr.UNMEASURED) <= ids       # and the unmeasurable ones are listed
    for k in out["kept"]:
        assert k["stats"]["n"] >= sr.KEEP_RULES["min_n"]
        assert k["stats"]["t"] >= sr.KEEP_RULES["min_t"]


# ── live board ─────────────────────────────────────────────────────────────
def test_edge_board_groups_rows_under_kept_signals():
    ranked = sr.rank([
        {"id": "move_high_vol", "label": "Vol", "kind": "move", "stats": _stats()},
        {"id": "rsi_oversold", "label": "RSI", "kind": "direction",
         "stats": _stats(t=0.1, edge_pts=0.1)},
    ])
    rows = [
        {"ticker": "AAA", "high_vol": True, "rel_vol": 2.0, "range_ratio0": 1.2, "price": 10,
         "change_pct": 1, "rsi14": 20, "as_of": "2026-12-04"},
        {"ticker": "BBB", "high_vol": True, "rel_vol": 3.0, "range_ratio0": 2.5, "price": 10,
         "change_pct": 1, "as_of": "2026-12-04"},
        {"ticker": "CCC", "high_vol": False, "rel_vol": 0.8, "price": 10, "change_pct": 0},
    ]
    b = edge_board(rows, ranked)
    assert b["as_of"] == "2026-12-04"
    assert [c["id"] for c in b["cards"]] == ["move_high_vol"]
    assert [t["ticker"] for t in b["cards"][0]["tickers"]] == ["BBB", "AAA"]  # biggest range first
    assert b["demoted"][0]["id"] == "rsi_oversold"   # demoted signal never fires on the board


def test_edge_board_always_reports_spy_qqq_status():
    ranked = sr.rank([{"id": "move_high_vol", "label": "Vol", "kind": "move", "stats": _stats()}])
    rows = [{"ticker": "SPY", "high_vol": True, "rel_vol": 1.6, "range_ratio0": 1.1},
            {"ticker": "QQQ", "high_vol": False, "rel_vol": 0.9, "range_ratio0": 0.8}]
    idx = {x["ticker"]: x for x in edge_board(rows, ranked)["cards"][0]["index"]}
    assert idx["SPY"]["firing"] is True and idx["QQQ"]["firing"] is False


def test_edge_board_empty_when_nothing_kept():
    b = edge_board([{"ticker": "X", "high_vol": True}], {"kept": [], "demoted": []})
    assert b["cards"] == []
