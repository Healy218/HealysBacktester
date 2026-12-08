# Actual 1–9 DTE launch — September 14, 2026

## Immediate-start update (supersedes the scheduled status below)

The user explicitly requested starting now. Replacement scope
`v6-short-dte-20260914-now` started at **20:01:57 UTC / 15:01:57 CDT**.
Both old `-launch` timers were disabled; new campaign and progress timers are
active. Source changes only scheduling orchestration: a frozen first-day start
exception, with the 08:30 UTC cutoff and existing 8GiB/200% CPU caps retained.
61 focused tests passed, including rejecting future-day daytime starts.
The fixed model/data policy and raw seal match the successful pilot lineage.

Scope SHA256: `170b630e0d91ed0df705bdfbdcc3c26bc446ae2cf197b56bcb9ed37f7f60b59b`.
Logs: `nn_meta/campaigns/v6-short-dte-20260914-now/v6/runs/`.
Progress: `logs/v6-progress/v6-short-dte-20260914-now/progress.txt`.
The full pipeline is running; model fitting follows dataset build and audit.

## Earlier scheduled launch record


The user authorized constructing the dataset and starting training after
checking this host's compute. The full campaign is enabled as
`v6-short-dte-20260914-launch`; first execution is 22:30 UTC September 14
(17:30 CDT). This is a scheduled pipeline, not an already-trained model.

## Compute and operating budget

AMD Ryzen 7 9850X3D: 8 physical cores, 16 threads. About 32GB installed RAM,
25GiB available at assessment; roughly 540GiB free NVMe. RTX 3060 Ti with
8GB VRAM is present but the fixed GBT implementation uses CPU. Latest inspected
paper pass consumed about 1.83GiB peak; paper and refresh services permit
roughly 18GB and 22GB respectively. Keep training in the declared overnight
window rather than assume all three maximum budgets fit simultaneously.

Generated units are installed and enabled: one campaign worker, two training
threads, CPUQuota=200%, MemoryHigh=7G, MemoryMax=8G, no swap, Nice=15;
22:30–08:30 UTC. Systemd and the runner enforce the cutoff. Completed symbols
and model seeds are resumable; interrupted symbol work may repeat. The timer
is nonpersistent, user lingering is enabled, and reboot during the off-hours
window waits for the next scheduled start. No finish-time estimate is yet
supported for all 449 symbols.

## Verification

The initial two-signal SPY pilot built ten raw rows but correctly failed final
assembly because both signals predated available PIT membership. No filter
was relaxed. A fresh pilot uses the first 16 frozen SPY MA proposals and all
five applicable short targets. It completed verify/build/assemble/audit:
80 raw rows, 70 executed, 146 filled legs, 76 rolls; 10 retained rows and
550 marks. Its 164 features, feature-contract identity, membership, marks,
entry/roll cash and actual DTE audits, and output receipts independently passed.
All 123,471 sealed raw cache files were checked. The 6GiB pilot cgroup reached
its cap (including cache) but completed successfully without an OOM failure;
this bounds the pilot, not the complete training workload. The full budget
is 8GiB and failures remain visible in logs/status.

60 focused tests passed this turn, including the real synthetic two-head
GBT smoke and immutable resume checks. Systemd validation passed all four
units; unrelated existing deadman executable-bit warnings were unchanged.
The new progress service succeeded with Telegram OFF; both timers are active.
Paper services, shared dependencies and all deployed model artifacts were
preserved. Dataset construction precedes three purged historical revalidation
folds and forty final GBT members; no short-DTE promotion or performance claim.

## Exact evidence and operation

- Scope: `nn_meta/campaigns/v6-short-dte-20260914-launch/v6/short_dte_scope.json`.
- SHA256: `9fae11f749313e563c13885a83a44d305de4491ed225134566684a7f43c136e6`.
- Full source equals the successful pilot's 304-file snapshot.
- Pilot: `nn_meta/campaigns/v6-short-dte-launch-pilot2-20260914/v6/`.
- Verification: `nn_meta/validation/v6-short-dte-launch-20260914/verification.json`.
- Compute: `nn_meta/validation/v6-short-dte-launch-20260914/compute.json`.
- Progress: `logs/v6-progress/v6-short-dte-20260914-launch/progress.txt`.
- Main service: `healys-v6-short-dte-20260914-launch.service`.
- Follow `runs/status.json` and `runs/service.log` beneath the scope base.

The previous prepared `v6-short-dte-20260914` scope and failed initial pilot
remain historical evidence; their full campaign units were never installed.
