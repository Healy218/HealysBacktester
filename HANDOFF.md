# Handoff — December 8, 2026 — server retired, code trimmed ahead of the Rust rebuild

## Focus

The user turned off everything tied to the Hetzner server, decided to rebuild
the core in Rust (FA first, all collection on the home box) in a new folder,
and asked for this codebase to be cleaned up first (choice: remove and
restructure). Previous handoff:
[HANDOFF-2026-10-11](handoff-history/HANDOFF-2026-10-11-uv1-uv3-before-pre-rust-cleanup.md).

## What changed

- **Server/alerts:** dead-man, archive pull, StockTwits push, FA health and FA
  monthly timers disabled. The server's SSH host key had changed; nothing
  logged into it.
- **Snapshot:** uncommitted V6/V7 work committed as-is (`666cff2`), tagged
  `pre-cleanup-20261208`.
- **Removal (`ed14a20`):** 896 unreachable modules and their tests, dead shell
  scripts, GCP/V6/V7 deploy files and unit templates. Docs, specs,
  validation evidence, model artifacts and data untouched. 60 retired unit
  files moved to `~/.config/systemd/user/retired-20261208/`; spent V6 timers
  disabled; stale `/tmp` worktree records pruned.
- **Restructure (`a0a2e5f`):** UV1/UV2 shared code moved to `nn_meta/uv1.py`,
  `nn_meta/uv2.py`; V8 alias hygiene to `nn_meta/universe_pit.py`. Scripts
  keep their paths (frozen specs and units name them). Bit-identical checks:
  12,113 UV1 trades vs the frozen `trades.parquet`, UV2 SPY returns, a
  40-session UV3 build, and the forward log re-recorded for 2026-11-25.
- **Live fixes (`63030ad`):** UV1 forward log never recorded a same-day
  session (403 inside Alpaca's 15-minute delay aborted the batch); now
  catches up and recorded 2026-11-30..12-08. V8 reconcile crashed every day
  after writing marks (`status` shadowed); fixed.
- **FA checkout:** HealysAutomation (a worktree of this repo) trimmed to FA on
  branch `ops/fa-trim-20261208` (`017c9b3`, tag `fa-pre-cleanup-20261208`);
  342 tests pass, FA units' scripts all present.
- **Docs:** CURRENT_STATE rewritten (old page archived), DECISIONS entry,
  systemd README, README components, AGENTS/DOCUMENTATION server lines, TODO,
  ROADMAP selection line. Kickoff prompt revised (FA first).

## Stopping point

Tests: 356 pass here, 342 in HealysAutomation. Nothing is pushed: the
session's push was blocked by the permission classifier.

## Next actions

1. User pushes: `git push origin main ops/fa-trim-20261208 --tags`.
2. User powers off or deletes the Hetzner server in its console.
3. User decides on a Python stopgap for Reddit/StockTwits collection (no backfill
   possible for those sources).
4. Install Rust, create `~/Coding/healylabs-rs`, start there with the kickoff prompt.

## Not done

- `run_v8_h1_paper.py` still loads `build_v8_sec.py` by file path; both carry the
  SEC contact e-mail in a User-Agent (see TODO).
- FA prices still blocked by one symbol (ROKU); FA news/Reddit/EDGAR/StockTwits
  stopped since 2026-11-05. Left for the Rust port per the user's plan.
