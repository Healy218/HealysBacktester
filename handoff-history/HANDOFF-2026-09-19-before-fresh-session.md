# Handoff — 7-2 compact build reset, September 19, 2026

V7 item 7-1 remains complete under the explicit conservative admission policy
recorded in [the closure review](docs/reviews/2026-09-18-v7-6-1-closure.md).
The deployed/live V6 system is the only V6 system in scope and its recurring
alert path was repaired and verified. The abandoned local short-DTE build was
deleted earlier; it is not the deployed V6 model and is not part of this work.

## 7-2 status

7-2 is still open. The parent rebuild is complete under current code: 591
securities, 667,239 history rows and 579,098 provisionally admitted sessions,
with the explicit noncash boundary exclusions preserved. The full calendar and
validation preflights passed their scoped checks, but no full V7 build has been
accepted and no V7 model is authorized for training.

## Oversized setup retired

The first full-catalog setup was stopped and removed. It reached 45/2,364
security-timeframe proposal stores (1.9%) while consuming 23.6 GiB, implying a
final footprint above 1 TiB and beyond the local disk budget. This was an
oversized scratch layout, not a validated V7 artifact. Its output and run logs
were deleted; V7 source datasets, parent validation artifacts and prior pilots
were not touched.

## Compact rebuild design

The replacement flow is coded but the full catalog has not been restarted:

1. Build causal features in per-security/timeframe scratch space.
2. Stream proposals into compact Parquet stores.
3. After proposal sealing, remove build-only `signals.npy` matrices and the
   unused normalized `averages.parquet` duplicate.
4. Retain causal bars, feature rows, positions, raw moving averages, compact
   proposals and integrity receipts for downstream assembly.
5. After freeze materializes final training rows, discard remaining build-time
   feature intermediates.

The compact-store contract, receipt rebinding and downstream-read path are
implemented and covered by 16 focused storage/compaction tests. A real AAPL
1-minute pilot was run under an earlier code fingerprint and reached sealed
feature/proposal output, but could not be resumed or compacted after the code
changed; its 1.4 GiB artifact is retained as failed measurement evidence.

A clean AMT (`BBG000B9XYV2`) 1-minute pilot completed under the current code:
19 epochs, 2,817 variants, 431,267 feature observations, 12,776 retained
proposals, 6,817 seconds runtime, about 9.8 GiB peak RSS, and a 483 MiB final
compact artifact at
`nn_meta/validation/v7-2-polars-pilot-20260919`. A single 1-minute store at
that size would project to roughly 1.1 TiB across 2,364 stores, so the compact
flow is materially better but still not sufficient for the desired local
footprint. The next reduction must materialize freeze/training rows and discard
the retained epoch-level feature intermediates. No full catalog restart is
authorized yet. Google Cloud Storage is not selected; external storage remains
available for backup.

## Thread/runtime fix

The V7 assembly test failures were caused by Polars being imported during test
collection before the fixture configured its thread budget. `tests/conftest.py`
now sets `POLARS_MAX_THREADS=1` before collection. The V7 assembly tests pass
6/6, while production workers retain the explicit one-inner-thread guardrail.
This fixes initialization reliability; it does not by itself increase the
production worker count or thread setting.

## Next session

Design and benchmark the final row-materialization/retention boundary. Compare
the compact proposal/feature artifact with the post-freeze training artifact
on one security and all four timeframes. Only after measured footprint,
throughput and recovery fit the disk budget should the four-worker full catalog
be scheduled with `--compact-final` and the single CLI progress bar. 7-3
through 7-7 remain queued.

Work on `main` with scoped commits. Do not alter V7 source datasets while
finishing the compact-build design or documentation.
