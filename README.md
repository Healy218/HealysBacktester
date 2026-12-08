# HealyLabs — options research lab

HealyLabs is a one-person options research lab. Experiments are pre-registered,
run once against frozen specs, and judged on held-out data with measured trading
costs; negative results are kept as evidence.

On 2026-12-08 this repository was cut down to what still runs or is still needed
as reference, ahead of a rebuild of the core in Rust (see [below](#whats-next)).
Everything removed is recoverable from tag `pre-cleanup-20261208`.

## What runs

Six systemd user timers on the home box run scripts from this checkout. There is
no remote server and no alerting.

| Job | When (ET) | Entry point | Writes |
| --- | --- | --- | --- |
| UV1 forward log (observation only, no orders) | Mon–Fri 14:05 | `scripts/record_uv1_forward.py` | `nn_meta/data_cache_uv1/forward/uv1_forward.csv` |
| V8 H1 paper test: signals | Mon–Fri 09:45 | `scripts/run_v8_h1_paper.py signals` | `nn_meta/validation/v8-paper-h1/` |
| V8 H1 paper test: trades (paper account) | Mon–Fri 10:31 | `scripts/run_v8_h1_paper.py trade --live` | same |
| V8 H1 paper test: reconcile | Mon–Fri 16:20 | `scripts/run_v8_h1_paper.py reconcile` | same |
| V9 option open-interest recorder | Mon–Fri 08:00, 18:00 | `scripts/record_v9_open_interest.py` | `nn_meta/data_cache_v9/open_interest/` |
| V9 Alpha Vantage earnings consensus | daily 07:00 | `scripts/fetch_v9_alphavantage.py` | `nn_meta/data_cache_v9/alphavantage/` |

Unit files are in [`deploy/systemd/`](deploy/systemd/README.md); the lineage of
these pipelines is in [`dvc.yaml`](dvc.yaml).

## Layout

```
scripts/        entry points only: the six jobs above, the frozen UV1–UV3 runners,
                the V8 builders, and the code-map tools
nn_meta/        shared library code
  uv1.py, uv2.py          UV1/UV2 data fetch, contract selection, returns
  universe_pit.py         point-in-time option-activity universe (V8 pool)
  v8_event_signals.py, v8_paper.py, v8_vol.py, v8_parallel.py
  session_calendar.py, config.py, decision_contracts.py, tradingview_*.py
v3/, signals/, indicators/   TradingView indicator ports used by the V8 features
options/, nn_options_signal/ option-contract data and selection helpers
tests/          regression tests for everything above
docs/           specs, decisions, experiment verdicts, reviews
```

Rules the cleanup established:

- **Scripts don't import scripts.** Shared code lives in `nn_meta/` and the
  scripts are thin command-line wrappers. Scripts keep their paths because
  frozen specs, `dvc.yaml` and the timers name them. One exception remains:
  the V8 paper job loads `scripts/build_v8_sec.py` by file path (see
  [TODO](TODO.md)).
- **Nothing is versioned by copying.** The old `_v2`…`_v12` copies are gone.
- **Code with no caller is removed, not kept "just in case".** Git history and
  the recovery tag hold it.

Code size after the cleanup: 69 modules, about 11,700 lines (down from about
160,000), plus 26 test files.

## Frozen research kept as reference

| Study | Spec | Verdict |
| --- | --- | --- |
| UV1 midday fade (SPY/QQQ, 10:30 CT) | [spec](docs/specs/UV1_MIDDAY_FADE_PREREG_20261011.json) | FAIL |
| UV2 one-hour scan | [spec](docs/specs/UV2_HOUR_SCAN_PREREG_20261011.json) | FAIL |
| UV3 full grid (stops, targets, holds) | [spec](docs/specs/UV3_FULL_GRID_PREREG_20261011.json) | FAIL |
| V8 H1 earnings drift | [contract](docs/specs/V8_CONTRACT_20261008.json), [confirmation](docs/specs/V8_H1_CONFIRM_PREREG_20261008.json) | passed; running as the paper test |
| V9 options experts | [plan](docs/specs/V9_OPTIONS_EXPERTS_PLAN_20261008.md) | closed, no edge |

Results, tables and evidence limits are in [EXPERIMENTS](docs/EXPERIMENTS.md).
The frozen outputs live under `nn_meta/validation/` and are never rewritten.

## Working here

```sh
./venv/bin/python -m pytest tests/ -q          # regression suite
./venv/bin/python scripts/run_v8_h1_paper.py status   # read-only paper ledger
./venv/bin/python scripts/build_dependency_graph.py   # refresh the code/data map
./venv/bin/python scripts/render_dependency_graph.py  # outputs/dependency_graph/
```

Secrets stay in the untracked root `.env`. Read [AGENTS](AGENTS.md) for the
session protocol and [CURRENT_STATE](docs/CURRENT_STATE.md) for exact paths
and dated observations.

## FA pipeline

The ticker-discovery pipeline (social, news, filings, fundamentals; monthly
frozen top-10 with a forward tracker) runs from a separate worktree of this
repository, `~/Coding/HealysAutomation`, on branch `ops/fa-trim-20261208`.
Its collectors that ran on the retired server stopped on 2026-11-05.

## What's next

The core is being rebuilt in Rust in a new project, FA first, with every data
collector on the home box. The kickoff prompt is
[docs/specs/RUST_REBUILD_KICKOFF_20261122.md](docs/specs/RUST_REBUILD_KICKOFF_20261122.md).
This repository stays the read-only reference and keeps running the jobs above
until each one is replaced and shown to produce the same output.

## History

[Decisions](docs/DECISIONS.md) record why choices were made,
[handoff-history/](handoff-history/) holds earlier handoffs and the pre-cleanup
state page, and [GOALS](GOALS.md) holds dated maturity assessments.
