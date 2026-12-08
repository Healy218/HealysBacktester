# Current state and artifact index

Rewritten 2026-12-08 after the pre-Rust cleanup. The previous page (V3–V7
runtimes, server and campaign pointers) is preserved at
[handoff-history/CURRENT_STATE-2026-12-08-before-pre-rust-cleanup.md](../handoff-history/CURRENT_STATE-2026-12-08-before-pre-rust-cleanup.md).
Observations below are dated; they do not prove a job is healthy now. Check
`systemctl --user list-timers` and each job's output for live state.

## Machines

- **Home box only.** The Hetzner server is retired (2026-12-08): its dead-man
  probe, archive pull, StockTwits push and the FA health/monthly timers are
  disabled on this box. The server itself was unreachable and its SSH host key
  had changed; it was not logged into. Power it off or delete it in the
  Hetzner console. No job here contacts it.
- No alerts are sent from this box (the dead-man was the only Telegram sender).

## Scheduled jobs (systemd user units from `deploy/systemd/`)

| Unit | When (ET) | Entry point | Output |
| --- | --- | --- | --- |
| `healys-uv1-forward` | Mon–Fri 14:05 | `scripts/record_uv1_forward.py` | `nn_meta/data_cache_uv1/forward/uv1_forward.csv` |
| `healys-v8-h1-signals` | Mon–Fri 09:45 | `scripts/run_v8_h1_paper.py signals` | `nn_meta/validation/v8-paper-h1/` |
| `healys-v8-h1-trade` | Mon–Fri 10:31 | `scripts/run_v8_h1_paper.py trade --live` (paper account) | same |
| `healys-v8-h1-reconcile` | Mon–Fri 16:20 | `scripts/run_v8_h1_paper.py reconcile` | same (`ledger.sqlite3`) |
| `healys-v9-oi-recorder` | Mon–Fri 08:00, 18:00 | `scripts/record_v9_open_interest.py` | `nn_meta/data_cache_v9/open_interest/` |
| `healys-v9-alphavantage` | daily 07:00 | `scripts/fetch_v9_alphavantage.py` | `nn_meta/data_cache_v9/alphavantage/` |

Observed 2026-12-08: the UV1 forward log had failed every trading day since it
started (same-day bars requested inside Alpaca's 15-minute delay) and the V8
reconcile crashed after writing its marks every day; both fixed in commit
`63030ad`. The forward log then recorded 2026-11-30 through 2026-12-08.

Other projects' units on this box: the FA jobs (from the HealysAutomation
checkout, below), the dashboard publisher (`HealyLabsDashboard`) and
`dk-daily` (DraftKings-Scripts). Retired unit files from this repo were moved
to `~/.config/systemd/user/retired-20261208/`.

## Code layout (69 modules, ~11.7k lines, plus 26 test files)

| Path | Contents |
| --- | --- |
| `scripts/` | The six job entry points above, the frozen UV1–UV3 runners, the V8 builders (PIT universe, bars, SEC, events), and the dependency-graph tools |
| `nn_meta/uv1.py`, `nn_meta/uv2.py` | UV1/UV2 data, contract selection and return construction shared by the runners and the forward log |
| `nn_meta/universe_pit.py`, `v8_*.py`, `session_calendar.py`, `config.py`, `decision_contracts.py`, `tradingview_*.py` | V8 universe and signals, calendar, shared configuration |
| `v3/`, `signals/`, `indicators/`, `options/`, `nn_options_signal/` | TradingView indicator ports and option-contract helpers the V8 code imports |
| `dvc.yaml` | Hand-written lineage of the live pipelines (frozen stages, nothing cached) |
| `outputs/dependency_graph/` | Code/data map (`scripts/build_dependency_graph.py`, `scripts/render_dependency_graph.py`) |

Removed code (V1–V7, incubator, ETFE, live scanners, GCP/server deploy) is
recoverable from tag `pre-cleanup-20261208`. Frozen specs, verdicts and
validation evidence under `docs/` and `nn_meta/validation/` are unchanged.

## Data locations

- UV1–UV3: `nn_meta/data_cache_uv1/`; frozen runs `nn_meta/validation/uv{1,2,3}-*-20261011-r0/`.
- V8: `nn_meta/validation/v8-pit-20261007-r0/`, `v8-events-20261008-r0/`, `v8-paper-h1/`.
- V9: `nn_meta/data_cache_v9/`.
- Sealed V7 payloads: MRHA drive (`/run/media/healy/MRHA/HealysBacktester/`).

## FA pipeline (separate checkout)

`/home/healy/Coding/HealysAutomation` is a worktree of this repository on branch
`ops/fa-trim-20261208` (trimmed 2026-12-08 to the FA pipeline; recovery tag
`fa-pre-cleanup-20261208`). Its timers collect Massive news and positioning
data, prices, fundamentals, features and evaluation into
`HealysAutomation/fa/`. Observed 2026-12-08: news, Reddit, EDGAR and StockTwits
stopped on 2026-11-04/05 (they depended on the server); prices stop at
2026-11-06 (one symbol, ROKU, fails validation and blocks the refresh); last
cohort 2026-10. The replacement is the Rust rebuild below.

## Rust rebuild

Kickoff prompt: [docs/specs/RUST_REBUILD_KICKOFF_20261122.md](specs/RUST_REBUILD_KICKOFF_20261122.md)
(revised 2026-12-08: FA first, all collection on the home box). The new
project goes in its own folder; this repo stays the read-only reference and
keeps running the jobs above until each is replaced.
