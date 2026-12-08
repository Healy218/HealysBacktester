# Handoff — proposal-to-dataset production connection implemented

Updated September 17, 2026. Main; no subagents. V7 goal remains active and
incomplete. No production dataset, model training, provider capture or V6 runtime
change this turn. Preserve unrelated dirty/untracked V6 work; never blanket stage.

## User correction: stop circling around readiness

The user explicitly challenged three days of validation/execution work without
finishing the build. We acknowledged that previous “close” updates overstated
readiness. Do not repeat that reassurance or equate test counts with launch
readiness. Continue along the executable data-to-training path, resolve concrete
input failures, and avoid unrelated acquisition and more standalone pilots.
A session reset is not a solution to prioritization. The prior conversational
turn was no V7 progress; this turn adds the missing assembly consumer.

## Implemented this turn

Review: `docs/reviews/2026-09-17-v7-dataset-assembly.md`.

- `nn_meta/v7/assembly.py`: every compact proposal produces five distinct DTE
  outcome records. Available tick features join all 222 columns through
  StoredFeatureRows. Observed replay labels, null unresolved targets and exact
  nanosecond horizons flow into factorized shards. Compressed paths/lineage,
  full outcome census, checkpoint reuse, input guards and completed validation.
  Long paths stream immediately instead of accumulating over a chunk.
- `nn_meta/v7/dataset_inputs.py`: actual EntryDemand, quote/trade archive,
  ContractReferences, DatedSectors, causal daily, StoredFeatureRows and replay
  adapters. First executed contract must match feature selection. Extended
  Alpaca calendar must agree with original sessions; daily dates/availability
  are explicit. Dated option class rows/rules are source-bound, never inferred
  from today's list. Missing future hours after an already completed exit do
  not block that earlier path. Missing required hours/captures remain explicit.
- Multiple bounded capture exports can be read together with one global payload
  cache; overlapping/duplicate captures are rejected. Payloads and inventory are
  frozen so concurrent new captures cannot sneak into a build.
- Expiry stock classification uses the midpoint of the same validated Alpaca
  quote and checks its security ID. Existing StockQuoteTape.mark intentionally
  returns a bid for physical stock valuation; it is not a midpoint API. That
  existing reader was preserved; the new adapter retains both quote sides.
- `scripts/build_v7_dataset.py`: accepts one or more concrete worker manifests,
  runs all four full-catalog timeframes per security with up to four processes,
  one inner thread and 100 GiB reserve. Writes immutable index/shards.json for
  the existing prepare_v7_training_fold.py. No downloads or training side effects.
- `tests/test_v7_assembly.py`: integrated real component code with explicitly
  fictional test captures, exact all-row float32 comparisons, stop labels,
  all-target census, missing trades, partial/completed recovery, mutation,
  underlying identity/midpoint, unused future hours and multi-export windows.

Input schemas and invocation are in the review. The production manifests still
need real full causal daily/market context, dated option session bundles and
actual execution capture. A source-bound manually authored schedule is not
proof of its historical correctness; full gates retain that review requirement.

**Not solved by this connection:** physical-exercise/stock delivery integration,
settlement-complete horizons for physical outcomes, global shared portfolio,
full-universe inputs, model campaign and resource feasibility. Existing replay
leaves failed expiry liquidation unresolved; do not force those labels complete.
No full assembly gate is passed. Per-chunk factorization is bounded in memory
but cumulative full-universe storage and LightGBM bins still need measurement.
Do not start a huge build based solely on these software integration tests.

## Verification

Six focused integration tests passed. First full suite (before final future-hours
and multi-export additions) passed 1,974 tests +18 subtests, 18 warnings, 120.82s.
Final full suite handle 43310; log `/tmp/v7-assembly-final-tests.log`. Check its
terminal result before committing or repeating tests. Previous handles 57791,
40762,63235,55945,68946 and 24240 are terminal. No acquisition jobs running.

## Next concrete dependencies

1. Supply complete causal daily/market context to the dataset worker. Existing
   components: causal_daily.py, full security history, raw daily, full surfaces,
   dated sectors. SPY (BBG000BDTBL9) has 1,129 captured sessions and surfaces;
   its 36 provider cash-action records remain unresolved, and saved publication
   matching has no SPY amount match. Resolve that specific reference and the
   remaining security action/identity cases; do not restart broad news downloads.
2. Supply dated class hours and merge actual proposal feature and entry/exit/mark/
   roll quote requirements before targeted capture. Existing six exports are
   pre-entry feature windows only. They do not provide execution coverage.
3. Run the connected builder with real captured inputs; use its concrete missing
   outcomes to finish execution/physical adapters. Then connect complete folds,
   predeclared trials, shared capital and measured full-resource gates.
4. The complete-universe readiness report still has eight substantive missing
   stages. Preserve the full requested scope; no narrow pilot can admit it.

## Existing real artifacts (preserved)

Latest prior commit `ba66543` built actual entry-feature demand. For AAPL
March15–May10,2022, all 11,268 variants and 757,595 proposals:
81,395 selections; 197,020 feature links; 55,126 distinct requests;
107 contracts; six exports; 7,472 union intervals; 603.15 hours per tape.
No ticks downloaded for this demand. Real audit receipt:
`0f2a0f8a2143a65edd74f221365610b417b54d56d10b8a4aeecd225e3a178e9c`.
Artifacts under nn_meta/validation: v7-entry-demand-20260917,
v7-entry-demand-exports-20260917, v7-entry-demand-verification-20260917.
Proposal root v7-compact-proposal-build-20260917/BBG000B9XRY4.
Full current readiness v7-readiness-20260917-entry-demand.json remains false.

Active scope docs/specs/V7_ACTIVE_INPUTS_20220315_OPTION_RISK.json; immutable raw
predecessor V7_ACTIVE_INPUTS_20220315.json. Source nn_meta/data_v7/start-20220315.
History v7-security-history-20260916; actions v7-compiled-cash-actions-20260916
(19 reviewed events:18 AAPL+DVN;10,340 provider records unresolved);
daily v7-stock-daily-20260916-midpoint; surfaces v7-surfaces-20260916-midpoint;
sectors v7-sectors-20260916-final; extended calendar
nn_meta/data_v7/exchange-calendar-20260916. See archived predecessor for exact
entry-demand build/audit commands, counts, resources and receipts.

## Fixed scope

March15,2022–September14,2026, cold start; no March8–14 active prices. All20
families,2,817 variants across1/5/15/30 minutes,222 columns,13 TradingView scopes,
10 tick features. Actual1–9 calendar DTE; targets1/2/4/5/7. Five shared slots,
10% equity premium, one symbol across TF. Max4 outer workers,1 inner thread,
100 GiB reserve,250 GB acquisition cap (not a target). Alpaca-only stock prices
and quotes; Massive options. Entire BBBY/FRC/REV/SI excluded with no replacement
or reranking; no OTC. Full funded physical delivery and observed stock liquidation
remain required where applicable. No invented intrinsic-value sales.

Arithmetic option bid/ask midpoint; separate .15% per-side costs. V6 fixed
7.5% and V7 fixed12.5% premium stops from purchased-leg midpoint. Preserve
strategy exits; no generic5% underlying stop for held positions. ITM expiry
15 minutes before dated class regular close; same valid trigger quote prices
sale. Missing quotes retry; retain quote timestamp vs observation clock.

## V6 alert investigation (read-only)

User sees recurring attention alerts and later sells without apparent buys.
Local saved state had six September17 entries and four exits (SLS,AVAV,FIG,SOXX).
Remote production .alert_batches.sqlite3 was queried read-only: all six entry
notices and all four exit notices have status sent. That proves notifier success,
not receipt on the user's phone. Relay was sent with36 events at19:19:45UTC.
No messages resent and no runtime/ledger/source changes.

At18:45 forward and18:56 risk checks, AMPX261030C00009500 lacked a valid quote
inside the30-second freshness window. The current rule blocks all new entries
on any unresolved held monitoring error. Independent risk/exit monitoring still
sells other existing positions when fresh quotes arrive. Thus partial operation,
not healthy/recovered. The generic error should not be mistaken for missing
notification records. FIG midpoint stop remains verified:1.485→1.37 after3h11m,
7.7441% premium loss and8.02046% net. User was told V7 was not near a promised
training start and the current V6 behavior was not fixed by this investigation.

Preserve V6 runtime /home/healy/Coding/HealysV6 at d252c5190c3ca261136966ffe43432b160adfc84,
branch ops/v6-option-risk-20260916, activation SHA
 d7ce5e3ebbcc58ddb894564b113cc35c210d0d35f4558123944f8cacf8c02f34.
Archived predecessor: handoff-history/HANDOFF-2026-09-17-before-dataset-assembly.md.
