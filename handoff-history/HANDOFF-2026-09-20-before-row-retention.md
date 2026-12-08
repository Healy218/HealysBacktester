# Handoff — 7-2 compact artifact still too large, September 19, 2026

V7 item 7-1 remains complete under the explicit conservative admission policy
recorded in [the closure review](../docs/reviews/2026-09-18-v7-6-1-closure.md).
The deployed/live V6 system is the only V6 system in scope and its recurring
alert path was repaired and verified. The abandoned local short-DTE build was
deleted earlier; it is not the deployed V6 model and is not part of this work.

## 7-2 status

7-2 remains open. The parent rebuild is complete under current code: 591
securities, 667,239 history rows and 579,098 provisionally admitted sessions,
with explicit noncash boundary exclusions preserved. Calendar and validation
preflights passed their scoped checks. No full V7 build has been accepted and
no V7 model is authorized for training.

## Retired oversized setup

The first full-catalog setup was stopped and removed. It reached 45/2,364
security-timeframe proposal stores (1.9%) while consuming 23.6 GiB, implying a
final footprint above 1 TiB and beyond the local disk budget. It was an
oversized scratch artifact, not accepted V7 evidence; no source or parent
validation dataset was removed.

## Compact pilot results

The compact flow is implemented: build per-security/timeframe scratch stores,
stream compact proposal Parquet, remove build-only `signals.npy` matrices and
unused normalized averages after sealing, and retain only the causal inputs and
receipts needed for downstream assembly.

A clean AMT (`BBG000B9XYV2`) 1-minute pilot completed under the current code:
19 epochs, 2,817 variants, 431,267 feature observations, 12,776 retained
proposals, 6,817 seconds runtime, about 9.8 GiB peak RSS, and a 483 MiB final
compact artifact at `nn_meta/validation/v7-2-polars-pilot-20260919`. That
per-store result projects to roughly 1.1 TiB across 2,364 stores. The full
catalog must not restart until the post-freeze artifact is measured.

## Next session

Design and benchmark the final row-materialization/retention boundary on one
security across all four timeframes. Compare pre-freeze compact stores with the
post-freeze training artifact, including recovery and downstream row reads.
Items 7-3 through 7-7 remain queued.
