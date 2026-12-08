# Handoff — 2026-09-20 — V7-2 running; V7-3 prepared

## Active run

The full compact catalog build is running at
`nn_meta/validation/v7-2-full-catalog-20260920-5-15-30`:

- 591 securities
- 5/15/30 signal timeframes only
- 1,773 target stores
- four outer security workers, one inner thread
- compact-final enabled
- CLI progress bar and hourly observer bound to the same output

The run is the remaining 7-2 execution step, not yet 7-2 completion evidence.
After it exits, verify every feature/proposal receipt, source binding, full
catalog census, 221-column downstream contract, footprint, peak RSS, resume
behavior and 100 GiB reserve. Do not mark 7-2 complete from process exit alone.

## V7-3 preparation

`docs/reviews/2026-09-20-v7-3-prep.md` records the launch boundary and sequence:
entry-demand derivation from sealed 5/15/30 stores, request-union and 250 GB
budget reconciliation, dated option sessions/reference inputs, then bounded
entry/mark/exit/roll/expiry/stock-delivery capture. No option capture has been
started. The next implementation step is a resumable all-security entry-demand
scheduler/manifest after 7-2 verification.

## Documentation changes

TODO, ROADMAP, dataset-assembly notes and the progress service references now
point at the active 5/15/30 run. Historical one-minute and pre-amendment pilot
artifacts remain historical and are not relabeled.

## Validation

The last full suite passed 2,339 tests, 18 subtests. The current documentation
and progress-observer edits were syntax-checked and the observer was run against
the active output; it reported 12/591 securities complete at that check.
