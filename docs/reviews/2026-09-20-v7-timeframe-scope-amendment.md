# V7 timeframe scope amendment — 2026-09-20

## Decision

The active V7 campaign drops the one-minute signal timeframe. The build scope
is now 5, 15 and 30 minutes, while option execution continues to observe
one-minute quotes and preserve the one-minute execution cadence.

## Contract impact

- 20 strategy families remain in scope.
- The catalog is 2,817 variants per timeframe and 8,451 variants per symbol.
- The row schema is 221 columns rather than 222; `timeframe_1` is removed.
- The active plan and both active-input specs carry new hashes.
- Existing one-minute artifacts are retained as historical files and are not
  relabeled as current evidence.

## Resource evidence

The current-code sequential benchmark produced complete 5/15/30 stores for
one security at roughly 217 MiB combined, versus roughly 478 MiB for the prior
one-minute pilot. The benchmark stores predate this catalog amendment and must
be rebuilt under the new plan/code fingerprint before they can support a
readiness decision.

This is a scope and resource decision, not a performance verdict or a claim of
full V7 build readiness.
