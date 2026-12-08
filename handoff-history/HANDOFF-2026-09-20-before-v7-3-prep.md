# Handoff — 2026-09-20 — V7 5/15/30-minute scope

## Current state

V7 signal scope is now 5/15/30 minutes. One-minute remains the observed
one-minute option-execution cadence only. The registered catalog contains all
20 strategy families, 2,817 variants per timeframe, and 8,451 variants per
symbol. The model row schema is 221 columns; `timeframe_1` is removed.

The active V7 plan and option-risk active-input spec were rehashed under the
amended catalog. The secondary historical active-input binding was restored so
captured history/action parents remain valid.

## Evidence

- Full suite: `2339 passed, 20 warnings, 18 subtests passed`.
- Focused scope/row/store/assembly tests are green.
- Existing current-code 5/15/30 compact pilot for `BBG000B9XYV2` is about
  217 MiB combined and is retained as pre-amendment historical evidence.
- The old one-minute pilot is retained as historical evidence; its stale
  fingerprint was not relabeled.
- An amended-contract full rebuild was started, then stopped before completion
  because the historical all-epoch replay was long-running. Its incomplete
  scratch directory was removed. Rebuild 5/15/30 under the new fingerprint
  before any readiness or release decision.

## Changes made

- `TIMEFRAMES` is `(5, 15, 30)`.
- Build, entry-demand, and pilot scripts default to 5/15/30.
- Active plan/catalog, row schema, specs, TODO, roadmap, decision log, and
  scope review document the amendment.
- Tests now use 5-minute fixtures where they exercise registered signal
  variants; one-minute low-level bar utilities remain available for raw
  execution support.

## Next

1. Rebuild the 5/15/30 stores under the amended plan/code fingerprint.
2. Verify all three stores against the active catalog and source bindings.
3. Continue V7-2 resource/readiness gates; do not advance the phase from this
   component pilot alone.
