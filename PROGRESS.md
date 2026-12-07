# FlowScanner — progress

## Last session: 2026-12-06 (branch `scanner-simplify`, NOT deployed)

### Done
- [x] Signal audit: replayed 8 years / 197 tickers through the production scan code
      (`core/signal_audit.py` → `data/signal_evidence.json`). Full table: `docs/SIGNAL_AUDIT.md`.
- [x] Finding: no directional signal beats base. Kept 2 move-size signals
      (volume 1.4x+ and 1.5x-ATR day → bigger next day; SPY/QQQ 76% / 73% vs 42% base).
- [x] `core/signal_rank.py`: one signal table shared by the audit and the live view, clustered stats,
      keep/demote rules. Quoted evidence from vol-oi and entry-lag included.
- [x] New default **EDGE** tab: only kept signals, each with hit rate vs base and n, plus today's
      names and a SPY/QQQ firing line. Endpoints `/api/edge` and `/api/edge/evidence`.
- [x] Bar is now EDGE · FIND · MORE. Flow/Scan/Sectors/Intel/GEX/UOA moved under MORE (code
      untouched, each shows its audit line). Call/put bias row only shows on the Flow tab.
- [x] Tests: 976 passed, 2 skipped (new: `tests/test_signal_rank.py`, `tests/test_api_edge.py`).
- [x] Screenshots: `docs/screenshots/edge-main.png`, `edge-live.png`, `more.png`
      (local only: `*.png` is gitignored).

### Next
1. Dante reviews the branch, then merges to master. Railway deploys on push to master.
2. Re-run the vol-oi put-flow check once the collector has 100+ sessions (currently 25).
3. Fix or drop the inside-day "expansion" claim in the old Scan code (the data says the opposite).
4. Optional: a bulk Form 4 pull to test insider buys; a FRED key to test the macro score.

### Blockers
- None for the branch. Deploying is Dante's call.
- No historical OI/flow on free data, so GEX and options flow can't be tested properly here.
