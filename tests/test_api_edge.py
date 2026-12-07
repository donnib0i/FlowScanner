"""/api/edge and /api/edge/evidence — the main view's data."""
from fastapi.testclient import TestClient

import web.app as webapp
from core import signal_rank as sr


def _client():
    return TestClient(webapp.app)


def test_evidence_endpoint_returns_kept_and_demoted_without_functions():
    r = _client().get("/api/edge/evidence")
    assert r.status_code == 200
    d = r.json()
    assert d["kept"], "the shipped audit keeps at least one signal"
    ids = {x["id"] for x in d["kept"] + d["demoted"]}
    assert set(sr.EXTERNAL) <= ids          # vol-oi / entry-lag studies are listed
    for x in d["kept"] + d["demoted"]:
        assert "pred" not in x
        assert "accuracy" in x and "verdict" in x
    for x in d["kept"]:
        assert x["accuracy"].startswith("hit rate ")


def test_unmeasured_entries_explain_why():
    d = _client().get("/api/edge/evidence").json()
    gex = next(x for x in d["demoted"] if x["id"] == "gex")
    assert gex["verdict"] == "unmeasured"
    assert "open interest" in gex["reason"]


def test_external_flow_study_is_demoted_for_thin_sample():
    d = _client().get("/api/edge/evidence").json()
    calls = next(x for x in d["demoted"] if x["id"] == "flow_calls_voloi")
    assert "too few sessions" in calls["reason"]


def test_edge_endpoint_uses_scan_edge(monkeypatch):
    import core.edge_live as el
    monkeypatch.setattr(webapp, "get_universe", lambda: ["AAA"])
    monkeypatch.setattr(el, "scan_edge", lambda tickers: {
        "as_of": "2026-12-04", "cards": [{"id": "move_high_vol", "tickers": [{"ticker": t} for t in tickers]}],
        "demoted": [], "meta": {}})
    r = _client().get("/api/edge")
    assert r.status_code == 200
    d = r.json()
    assert d["cards"][0]["tickers"] == [{"ticker": "AAA"}]
    assert "last_updated" in d
