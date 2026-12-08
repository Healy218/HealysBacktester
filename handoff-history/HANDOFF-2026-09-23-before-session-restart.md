# Handoff — 2026-09-22 — dashboard repair, server retirement, V7-2 remains active

## Active research work

The current phase remains V7-2. The full compact catalog build is managed by
`healys-v7-catalog-build.service` and writes to
`nn_meta/validation/v7-2-full-catalog-20260922-rebuild-5-15-30`:

- 591 securities
- 5/15/30 signal timeframes only
- 1,773 target stores
- four outer security workers, one inner thread
- compact-final enabled
- persistent user-systemd service with checkpoint resume and restart-on-failure

Do not begin V7-3 capture until V7-2 is sealed and its full-store, source,
catalog, footprint, recovery and disk-reserve evidence is verified. The launch
boundary remains in `docs/reviews/2026-09-20-v7-3-prep.md`.

## Production/server state

- V5 is the only active server expert.
- V6 remains home-hosted experimental paper mode; it places no broker orders.
- Retired v3, v31 and v4 model directories were archived to Drive and removed
  from the server after verification.
- The obsolete EOD close-panel process and outputs, disabled V6 observer, and
  stale retired-v3 ORCL monitor were removed. Shared stock/option feeds remain
  because V5 uses them.

## Stonks dashboard repair

The home publisher now uses `/home/healy/Coding/HealysAutomation` for home
artifacts and `/home/healy/Coding/HealysV6/nn_meta/live/v6_server` for V6 state.
It has `V6_FORWARD_ROOT`, `V6_FORWARD_EVIDENCE`, and the corrected broker-ledger
path configured.

The broker export was rebuilt from the cleaned V6 portfolio: 13 closed trades,
one open trade, realized/marked P/L **+$1,906.33** on $10,000, and one open
position without a fresh mark. The exporter now emits the required top-level
schema and timezone-qualified timestamps. The live Firestore home payload was
republished, passed the exact frontend schema validator, and contained V6,
Research, Training and FA data with no publisher issues.

FA currently has a fresh 300-symbol feature snapshot and 2,998 unique news
items; its evaluation remains `insufficient-purged-history` with 120 labeled
rows, so it is exploratory evidence rather than a performance verdict.

## Next proposed work

The AI artifact incubator is recorded in TODO item 8, ROADMAP and
`docs/specs/AI_INCUBATOR.md`. Its immutable bundle contract, compatibility
checks, read-only sandbox, common metrics, receipts, resource budgets and
checkpoint/resume behavior are implemented. The real Keras replay entrypoint
has been exercised against repacked V5/V6 bundles and correctly failed closed:
the current V6 forward snapshot has no complete model feature matrix. The
strict point-in-time capture CLI and manifest/request wiring are now
implemented. `strat_volume` is derived only from the recorded strategy
identity; a full historical capture and 128-row real V6 replay smoke test
loaded all 40 Keras members and produced scored output under bounded threads.
The current 2026-09-22 V6 pass is published against the actual live V6 GBT
contract at `incubator/artifacts/v6-live-20260922/` with 304 rows and all 164
features. Its 40-member bundle loaded successfully and produced 304 read-only
predictions; the receipt is `executed_pending_outcome` because candidate-level
returns are not yet available. The older Keras bundle is retired from V6 daily
use because its `prem_spot` contract does not match the live causal pass. The
after-close service/timer remains installed but disabled, and V7 onboarding
remains gated until outcomes are joined.
The exact-identity outcome joiner is implemented, but the current V6 ledger's
48 cycles contain only `opened`/`unfilled` allocation events and no candidate-
level `net_return`; no score was manufactured.

## Validation

This session validated the live Firestore payload against the dashboard's exact
frontend schema and verified a successful home publisher run with no issues.
The full suite is green at **2,357 tests, 20 warnings and 18 subtests** from
the prior replay slice; the incubator-focused suite is green at **26 tests**
after capture. Preserve unrelated dirty work in the working tree. The active
V7 catalog builder and progress watcher must not be stopped for incubator work.
