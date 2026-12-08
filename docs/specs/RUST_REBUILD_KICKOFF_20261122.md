# Kickoff prompt: HealyLabs core rebuilt in Rust

Paste everything below the line into a fresh session started in the new project's
directory (an empty git repo, e.g. `~/Coding/healylabs-rs`). Written 2026-11-22 from
the static code map of HealysBacktester (commit a711550 plus uncommitted work).
Revised 2026-12-08: the FA discovery pipeline is now the first thing to port, and
all data collection moves to the home box (the Hetzner server is retired).

---

## Who you are working for and why this project exists

I run HealyLabs, a one-person options research lab. Two Python repos hold the work:

- `/home/healy/Coding/HealysBacktester` (~170k lines, 1,328 files): options
  research, backtests and the live paper jobs.
- `/home/healy/Coding/HealysAutomation`: a sibling of the first that holds the
  **FA pipeline** (`fa/`, ~2,000 lines plus 430 lines of collectors in
  `fa/collectors/`, run by `scripts/fa_runtime.py`).

Both work but grew by accretion. I want a clean rebuild of the core in Rust with
better data structures, starting with FA, and I want the old repos to keep
running untouched until each piece of the new one has proven it reproduces the
old results.

Treat both old repos as **read-only reference**. Never edit them, never run their
training or capture jobs, and never place orders from them. The FA archive in
`HealysAutomation/fa/archive/` is irreplaceable point-in-time history: read it,
never write to it.

## What the code map of the old repo showed (learn from this)

The map lives at `/home/healy/Coding/HealysBacktester/outputs/dependency_graph/`
(`index.html`, `graph.json`, `findings.json`, `svg/*.svg`). It is built by
`scripts/build_dependency_graph.py` and `scripts/render_dependency_graph.py`, and the
hand-written lineage of the live pipelines is in that repo's `dvc.yaml`. Read
`findings.json` and `dvc.yaml` before designing anything.

- **What actually runs is small.** The enabled systemd timers reach about 10
  Python files (~1,850 lines) in HealysBacktester. Everything else is closed
  research (V3–V7), tooling or tests.
- **Scripts were used as libraries.** 259 script→script imports, 13 run-time loads
  of scripts by file path (`importlib`), and 10 library modules importing `scripts/`.
  One script (`download_v7_data.py`) had 52 importers.
- **Code was versioned by copying.** 81 scripts are `_v2…_v8` copies across 26
  families (8 copies of one scanner). HealysAutomation is itself a copy of the
  whole repo.
- **Data locations were strings.** Paths like `nn_meta/validation/<run>/` were
  built ad hoc in each script, sometimes from env vars (`NN_META_POOL`,
  `NN_META_RESEARCH_ROOT`). `nn_meta/validation` alone is 56 GB of mixed run
  outputs with no index. Lineage had to be reverse-engineered with heuristics.
- **One remote box was a single point of failure.** FA's news, Reddit and EDGAR
  collectors ran on a Hetzner server; StockTwits ran at home but had to pull from
  the server before collecting. When the server went dark around 2026-11-05,
  five sources and everything downstream of them stopped, and the only alarm was
  a separate dead-man probe.
- **One bad input stopped a whole job.** The daily price refresh rejects all 139
  symbols when one (ROKU) fails validation, so prices, the cohort tracker and
  the feature snapshots have all been stale since 2026-11-06.
- **No import cycles**, and the library layering was mostly sound. The problem
  was everything around the library, not inside it.

The rebuild must make each of those mistakes impossible by construction, not by
convention.

## Research rules that carry over unchanged (non-negotiable)

1. **Point-in-time inputs.** No feature may use data published after the decision
   time. Capture time is not publication time. Every archived row keeps both.
   Rows fetched later to fill a gap (backfill) carry their real fetch time and a
   `backfill` flag; never back-date a capture time.
2. **Pre-registration.** Every experiment is a frozen spec (variants, cost model,
   date splits, statistics, pass bar) committed before any signal-return
   relationship is examined. The runner refuses to run a spec whose hash changed
   after freezing, and refuses to overwrite a completed run (single-shot).
3. **Splits.** Development period, then a held-out confirmation period that is only
   run for candidates that pass development.
4. **Multiple testing.** Family-wise control by permutation null (shuffle days'
   signals, keep returns), as in UV2/UV3; Holm where specs say so.
5. **Measured costs.** Options: buy at mid × 1.05, sell at mid × 0.95. Mid =
   minute trade VWAP (Alpaca has no historical option quotes). Stock: 1 bp per side.
   Stop/target exits fill at the next traded minute's VWAP.
6. **Sizing.** Fractional Kelly computed only from out-of-sample trade statistics,
   with 10–20% downside caps.
7. **Frozen artifacts and provenance.** Never relabel an old artifact to pass a
   contract check. Every output records its spec hash, input hashes and code version.
   FA monthly rankings are frozen when made and never edited.
8. **Paid data** only if paper evidence justifies it. Current sources: Alpaca free
   tier (SIP 1-min and daily stock bars, option bars, contract open interest, news),
   Massive (news, float, short interest, short volume, disclosures, financials),
   SEC EDGAR, Alpha Vantage, Finnhub, the Reddit API and StockTwits public
   endpoints. Check each provider's current plan limits before setting rates.

## Architecture I want

A Cargo workspace producing **one CLI binary** (`hl`) with subcommands, plus a
Python extension module for research.

```
crates/
  hl-core        domain types: instruments, sessions, bars, orders, fills, money
  hl-calendar    exchange sessions, half days, time zones (ET/CT), as-of logic
  hl-store       typed artifact store: content-addressed, manifest-indexed Parquet
  hl-providers   Alpaca / Massive / EDGAR / Alpha Vantage / Finnhub / Reddit /
                 StockTwits clients behind one budget-aware rate limiter
  hl-collect     source collectors: fetch, timestamp, append; nothing else
  hl-fa          FA: entity resolution, attention/sentiment scores, ranker,
                 monthly cohorts, forward tracker, feature snapshots, evaluation
  hl-sim         event-driven fill and exit simulation (stops, targets, holds)
  hl-stats       grids, permutation nulls, Holm, Kelly sizing
  hl-specs       pre-registration specs: schema, freezing, hash enforcement
  hl-pipeline    declared stages (inputs -> outputs); lineage graph from declarations
  hl-cli         the `hl` binary: subcommands for each stage and live job
  hl-py          PyO3 bindings (built with maturin) so Python research calls Rust
```

Rules that replace the old habits:

- **No scripts.** A job is a subcommand or a declared stage. Shared code lives in a
  crate. Nothing loads code by file path.
- **Version specs and data, not code.** Behavior changes are new spec versions or
  explicit flags, never copied files.
- **Paths are typed.** The store hands out locations by artifact identity, for example
  `Artifact { kind: Bars1m, symbol, date_range, source, spec_hash }`. No module builds
  data paths from strings or env vars.
- **Lineage is a by-product.** Each stage declares its typed inputs and outputs, so
  `hl lineage` can print the DAG (and export DOT/Graphviz). No hand-written DVC file.
- **One machine, no remote dependencies.** Everything runs on the home box. No job
  may need another host to be reachable in order to do its own work.
- **Fail per item, not per job.** A collector or refresh that covers many symbols
  or sources records each failure (symbol, reason) and carries on with the rest.
  It exits non-zero only when coverage drops below a stated threshold.
- **Python is a client, not a dependency of the core.** Research notebooks and
  PyTorch/sklearn models live in a `python/` folder and call `hl_py` functions.
  Arrow/Parquet is the only interchange format. The Rust core never embeds a Python
  interpreter. If a stage needs a model, it calls a Python process with Parquet in
  and Parquet out, recorded as a stage like any other.

### Data structures to get right first

- **Instruments:** `Equity(Symbol)`, `OptionContract { underlying, expiry, right,
  strike }` with lossless OCC symbol parsing and formatting
  (`SPY250905C00647000`). Strikes are integer milli-dollars, never floats.
- **Time:** UTC `Timestamp` internally; `SessionDate` and `MinuteOfSession` from
  the calendar; conversion to ET or CT only at the edges.
- **Money:** integer cents (or a fixed-point decimal) for prices, fills and P&L.
  Returns and statistics may be f64.
- **Bars:** columnar (Arrow) and partitioned by source, symbol and session date.
  A missing minute is distinguishable from a quiet minute (an explicit
  coverage mask).
- **Captured records (FA):** `Record { source, record_id, revision, captured_at,
  published_at: Option, backfill: bool, payload }`. Append-only; a changed payload
  is a new revision, never an overwrite. Dedupe keys are declared per source.
- **Specs:** serde structs with a canonical serialization, frozen by hash.
- **Run records:** an immutable manifest per run (spec hash, input artifact ids,
  git commit, start/end time, verdict). Runs are listed and queried through the
  store, not by browsing directories.
- **Job health:** every scheduled job writes a typed receipt (started, finished,
  items ok, items failed with reasons, coverage). `hl health` reads receipts and
  data freshness and reports per source and per job.

### Engineering defaults

- Parallelism: rayon for grids, sized from available cores, not hard-coded.
  Vectorized or columnar code over per-row loops.
- One shared rate limiter per provider across all jobs, which also enforces
  **daily budgets**. Alpha Vantage's free tier is 25 requests a day and is already
  used by the V9 earnings-consensus pull, so FA may only use what is left.
- Bounded memory: stream partitions; never load a full multi-GB dataset at once.
  Big jobs run under `systemd-run --user --scope -p MemoryMax=…`.
- Errors: `thiserror` in libraries and `anyhow` in the CLI; structured logs with
  `tracing`.
- Tests: unit tests per crate, property tests for parsers and the simulator, and
  golden-file parity tests against the old repos' outputs.
- Secrets stay in an untracked `.env` file. Never print or commit them. Contact
  details for API user agents (SEC EDGAR requires one) come from an env var.
- Alerts: none by default. If I later ask for alerts, they go through one
  notifier module, are rate-limited, and are off unless configured.

## The FA pipeline (port this first)

Read `HealysAutomation/docs/specs/FA_SPEC.md`, `fa/`, `fa/collectors/`,
`scripts/fa_runtime.py` and `deploy/fa-runtime.json` before designing it.

**Goal:** a monthly, frozen Top-10 ranking of tickers built from social attention,
news, filings and fundamentals, with a forward-return tracker as the real metric.
Anti-footgun rules from the spec carry over: point-in-time scores, corroboration
from at least two independent source families, a liquidity floor (ADV and option
OI), and velocity z-scores against each ticker's own 90-day baseline.

**Archive as of 2026-12-08** (`fa/archive/<source>/<yyyy-mm>.parquet`):

| Source | Rows | Newest | Dedupe key | State |
|---|---|---|---|---|
| news (Finnhub, Alpha Vantage) | 137k | Nov 5 | provider, url | stopped (ran on server) |
| reddit / reddit_comments | 11.5k / 1.08M | Nov 5 | post_id / comment id | stopped (ran on server) |
| edgar (daily index) | 114k | Nov 4 | path | stopped (ran on server) |
| stocktwits / stocktwits_sentiment | 55k / 106k | Nov 5 | per collector | stopped (needed the server) |
| news_alpaca | 73k | Nov 16 | record_id, revision, ts_utc | failing |
| news_massive | 37k | live | record_id, revision, ts_utc | running |
| fund_float, fund_short_interest, fund_short_volume, fund_disclosures | ~25k each | live | record_id, revision, ts_utc | running |
| fund_financials | 6.6k | Oct 9 | record_id, revision, ts_utc | all 300 symbols failing |

Downstream state: daily prices (139 symbols, Alpaca SIP) stop at 2026-11-06;
monthly cohorts exist for 2026-09 and 2026-10 only (`fa/artifacts/prospective/`);
the last feature snapshot is 2026-09-28; `fa-evaluate` last succeeded 2026-12-06.

**Collection plan (new):** every collector runs on the home box from `hl` timers.

- Restart the stopped sources first: Reddit (official API), StockTwits (public
  endpoints; must run from a residential IP), EDGAR daily index, and Finnhub /
  Alpha Vantage news within budget.
- Keep Massive news, the Massive positioning datasets and Alpaca news running.
- Find out why Alpaca news and Massive financials fail, and fix them, before
  porting their collectors.
- Backfill what providers allow, flagged as backfill: EDGAR from 2026-11-04,
  Massive and Alpaca news by date range. Reddit beyond its recent listings and
  StockTwits trending snapshots cannot be refetched; record those gaps explicitly
  in the store so features can see them.
- Daily prices: per-symbol failures are logged and skipped, never fatal.

## Milestones (each closes on its acceptance check, in order)

**M0 — Skeleton.** Workspace, CI (`cargo fmt`, `clippy -D warnings`, `cargo test`),
`AGENTS.md`/`TODO.md`/`HANDOFF.md` following the old repo's session protocol, an
empty `hl` CLI and `hl-py` importable from Python.
Accept: `cargo test` and `python -c "import hl_py"` pass.

**M1 — Core types and calendar.** Symbols, instruments with OCC round-trip,
sessions with half days, money types.
Accept: OCC parse/format round-trips every contract symbol in
`HealysBacktester/nn_meta/data_cache_uv1/contracts/`. Session lists match the old
`nn_meta.session_calendar` for 2016–2026.

**M2 — Store and FA archive import.** Typed artifact store, the `Record` type, job
receipts and `hl health`. Import a copy of the whole FA archive.
Accept: for every source, imported row counts, dedupe-key sets and a per-month
content hash match the Python archive exactly; `hl health` reproduces the table
above.

**M3 — FA collectors on the home box (the new collection plan).** All sources in
`hl-collect` with the shared rate limiter and daily budgets, plus the backfills
and gap records.
Accept: one week with every source collecting on schedule, written to the new
store only. For sources the Python side still collects, the two outputs match on
dedupe keys over the same week. A deliberately failing provider or symbol is
logged and does not stop the others.

**M4 — FA downstream parity.** Daily prices, entity resolution, scores, ranker,
monthly cohorts, tracker, feature snapshots and evaluation.
Accept: given the archive frozen at each cohort's ranking date, the Rust ranker
reproduces the 2026-09 and 2026-10 top-10 files exactly, the tracker reproduces
their forward returns, and feature snapshots match the 2026-09 Python snapshots.
Then the November cohort is built, flagged as late, and I decide on cutover.

**M5 — Alpaca bars.** Alpaca stock and option bar ingestion with resumable,
rate-limited fetching.
Accept: re-ingest SPY and QQQ 1-minute bars for a sample month and match the old
`data_cache_uv1/stock` files row for row (timestamps, OHLCV, VWAP).

**M6 — Simulator and UV1 parity.** Event-driven entries and exits under the cost
model above.
Accept: reproduce all 12,113 trades in the old
`nn_meta/validation/uv1-midday-fade-20261011-r0/trades_for_review.csv` exactly
(same contracts, entry/exit prices, returns), then UV2's no-stop 1-hour returns,
then UV3 stop/target exits on the old repo's toy checks.

**M7 — Stats and grid engine.** Permutation null, Holm, Kelly.
Accept: UV3's full grid (~2.4M option cells) reproduces the old `cells_*.parquet`
and verdicts, and runs faster than the old numpy version (report both timings).

**M8 — Live jobs, side by side.** Port the UV1 forward log (Mon–Fri 14:05 ET, no
orders), the V9 OI recorder (08:00 and 18:00 ET) and the Alpha Vantage pull, with
new systemd units, alongside the old ones.
Accept: two weeks of identical outputs, then I decide on cutover.

**M9 — V8 H1 paper test.** Signals at 09:45, trades at 10:31, reconciliation at
16:20 ET, on a paper account.
Accept: dry-run parity with the old job's signals and planned orders for two
weeks before any paper order is placed from the new code. I approve the first
paper order myself.

**M10 — Python research layer.** `python/` with a notebook template and one
PyTorch example reading store artifacts through `hl_py`, written back as a
declared stage.

## Out of scope unless I ask

V3–V7 models and captures, the incubator, ETFE, the dashboard, remote servers of
any kind, alerts, and any live-money execution. Port them only by explicit
decision, each as its own milestone with a parity check.

## How to work with me

- Start by reading the code map files, the old repo's `AGENTS.md`,
  `DOCUMENTATION.md#traps`, `docs/specs/UV1_MIDDAY_FADE_PREREG_20261011.json`, and
  the FA files listed above. Then propose the M0–M2 plan before writing code. Ask
  about anything in this prompt that conflicts with what you find.
- Small, single-purpose commits on `main`; push completed work.
- When a parity check fails, show me the differing rows. Don't explain them away.
  I distrust fast "it fails" answers: always state what was tested and what was
  not, and give me CSVs I can check.
- Never place an order, change a broker setting or install a systemd timer without
  my explicit go-ahead in chat.
