# Actual 1–9 DTE V6 campaign implementation

The user accepted keeping the experimental V6 paper producer on the home
coding host, with Hetzner monitoring and delivering alerts, and requested the
separate actual-1–9-DTE training campaign. No scanner migration was performed.
Direct service inspection confirmed the local producer and no Hetzner forward
service. The latest inspected local pass began at 17:00:05 UTC and succeeded.

## Implemented and prepared

Campaign: `v6-short-dte-20260914`. Scope and isolated source snapshot:
`nn_meta/campaigns/v6-short-dte-20260914/v6/short_dte_scope.json` and `source/`.
All 449 frozen symbols and their existing underlying proposal parameters remain
in scope. The prepared campaign has **not been launched**; its systemd units
have been generated and validated, but not installed or started.

`NN_META_SHORT_DTE=1` enables a distinct selection policy and feature-contract
suffix. Defaults retain broad-DTE behavior. Entries and every replacement leg
resolve a prior-date catalogue contract, validate the OCC identity, and enforce
1 through 9 actual calendar days. Delayed purchases that have become 0DTE are
also rejected. Missing contracts/fills are retained; a failed replacement ends
the position after the prior sale and retains cash.

The target grid is `[1,5]`, with `[2,4,7]` appended for the same fifteen frozen
weekly symbols. Nearest expiry, earlier expiry, nearest raw ATM strike, lower
strike, and OCC identity provide deterministic selection. The feature
`dte_frac` retains its original denominator of 45. A short target alone is never
used as proof that the resolved contract is eligible.

Historical labels keep the original causal aggregate open/close and roll
convention, with 0.15% modeled cost per side. They do not impersonate current
ask/bid fills or adopt the paper runtime's 15-minute expiry cutoff. This first
trial fixes GBT/Huber, EV .05, no drawdown brake, five slots, one position per
symbol and the 10% cap, matching the deployed selection. It does not search
families or thresholds again. There is one declared configuration, three
post-freeze historical folds and forty final member pairs. Raw return tails are
preserved; magnitude winsor bounds are computed from training rows only.

The comparison uses the unchanged broad-DTE frozen proposal baseline, including
its original DTE winners, with both books assigned the same calendar boundaries
and exit-time purge. Original winning DTEs are retained as control metadata,
never presented as valid short-DTE winners. Every reported selected book also
goes through the independently implemented cash ledger. Historical results,
including the final validation tail, remain inspected revalidation. Future
evaluation dates must be declared separately before their outcomes are read.

## Runner and resource limits

`scripts/v6_short_dte_campaign.py` provides preview, preparation and resumable
`verify-inputs`, `build`, `assemble`, `audit`, `train` stages. It copies source
and required literal/PIT inputs into the campaign, binds dependency versions
and hashes, checks repaired raw-cache hashes, and generates new option request
inventories, tick stores, rows, marks and model artifacts. It never copies old
labels or calls the broad-DTE continuation/finalizer.

Compatible raw tick captures are verified and rematerialized for the newly
selected requests. The prepared scope permits fetching genuinely missing
historical tick windows from the existing account during the later build.
Missing windows are recorded; entitlement/coverage failures stop the stage.
No network download was started during implementation.

Generated services cap the campaign at one worker, two training threads, 200%
CPU and 8 GiB RAM with no swap. The nightly timer starts at 22:30 UTC; a runtime
deadline stops work by 08:30 UTC, ahead of the 09:00 refresh. Full runs require
the campaign's systemd cgroup; day-time and unbounded manual full runs are
refused. Symbols, tick captures, stages and seed jobs have separate receipts.
The dedicated progress timer follows the exact new campaign and writes the
existing progress output format; Telegram remains off. Existing paper and
completed-training services were not rebound or changed.

The source may be previewed with:

```bash
./venv/bin/python -m scripts.v6_short_dte_campaign --campaign a-new-short-dte-name
```

The already-prepared campaign's units are in
`nn_meta/campaigns/v6-short-dte-20260914/v6/units/`. Do not rerun `--prepare`
over that scope. Install its named training/progress services and timers only
when proceeding to the campaign run. Its full raw-input verification and
449-symbol rebuild are outstanding; successful implementation checks are not
evidence that the full training run has completed or will fit its resource cap.

## Verification

- 145 focused tests passed, covering default compatibility, 0/1/9/10-day
  boundaries, ties, aliases, weekends/holidays, rolls, delayed 0DTE fills,
  missing replacements, cash reconciliation, selection funnel, source
  isolation, watcher identity, and scheduling.
- A synthetic 164-feature GBT classifier/magnitude smoke fitted both heads,
  produced finite predictions, preserved raw returns, used train-only winsor
  bounds and refused a tampered member receipt. This is a numerical test.
- Offline SPY pilot: two frozen MA proposals across five targets, ten requests,
  five selected/executed variants, eleven legs and six rolls. All executed
  entry/roll DTEs and independent cash labels passed. Six distinct tick-store
  rows include the deduplicated unselected decision. Evidence:
  `nn_meta/validation/v6-short-dte-20260914/`. Earlier failed attempts are
  retained rather than overwritten.
- The prepared source snapshot loaded the existing feature context, produced
  the SPY 15,580-by-96 technical projection, exposed the 164-feature model
  schema, and loaded all 6,311 frozen monthly membership records.
- Ten actual SPY rows matched all 106 expanded technical/tick feature values
  exactly against the retained parent rows, including missing values; their
  `dte_frac` scaling also matched. Evidence: `projection-parity.json` beside
  the final offline pilot. This checks matching selected contracts, not the
  full campaign's new rows or future performance.
- `systemd-analyze --user verify` passed for all four generated units.

Full dataset construction, full campaign training, future evaluation, and
deployment remain separate pending work. The deployed broad-DTE paper model
and its open positions were preserved.
