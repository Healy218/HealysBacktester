# Handoff — 7-2 row-retention boundary implemented, September 20, 2026

V7 item 7-1 remains complete under the explicit conservative admission policy
recorded in [the closure review](docs/reviews/2026-09-18-v7-6-1-closure.md).
The deployed/live V6 system is repaired and verified. No V7 model is authorized
for training.

## 7-2 status

7-2 remains open. The parent rebuild is complete under current code: 591
securities, 667,239 history rows and 579,098 provisionally admitted sessions,
with explicit noncash boundary exclusions preserved. No full V7 build has been
accepted.

## Retired oversized setup

The first full-catalog setup was stopped and removed. It reached 45/2,364
security-timeframe proposal stores (1.9%) while consuming 23.6 GiB, implying a
final footprint above 1 TiB and beyond the local disk budget. It remains
retired; the full catalog must not restart until the post-freeze footprint is
measured.

## Completed in this session

`nn_meta.v7.assembly.release_build_stores` now defines the post-freeze storage
boundary. It requires receipt-verified assembly, binds the exact feature and
proposal parents, records a file-level SHA-256 release intent and byte count,
then removes only those two explicit build stores. Factorized rows, outcomes
and lineage remain readable through `verify_assembly` and fold consumers.
Interrupted deletion is recoverable; changed surviving files are rejected.

The focused assembly/proposal-store tests pass 14/14. The full suite passes
2,343 tests plus 18 subtests. See [the retention review](docs/reviews/2026-09-20-v7-row-retention-boundary.md).

## Measured evidence and remaining work

The current real AMT (`BBG000B9XYV2`) 1-minute compact pilot retains
501,317,938 bytes (~478.2 MiB): 499,250,275 bytes of causal features and
2,067,663 bytes of compact proposals. It has no completed option-tick
assembly and covers only one timeframe, so this is not final-row or readiness
evidence.

Next: run one real security through all four timeframes with dated option
captures, materialize final rows, measure peak disk/runtime, interrupt and
resume at a sealed boundary, verify downstream fold reads after release, and
compare the result with the 100 GiB reserve and total-project budget. Items
7-3 through 7-7 remain queued.

Work on `main` with scoped commits. Do not alter V7 source datasets while
finishing the retention benchmark.
