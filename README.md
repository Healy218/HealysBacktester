# HealyLabs — options research and MLOps lab

HealyLabs develops, evaluates and operates multiple options-trading model
artifacts and specialist researchers. It is an ongoing laboratory: better data,
reproducible experiments, reliable execution and evidence of incremental value
feed the next research cycle. Individual milestones have completion gates;
there is no final model that ends the project.

The shared research path is:

**Point-in-time data → frozen strategy proposals → causal features and labels →
chronological evaluation → frozen model artifacts → continual dataset/model updates →
gated paper/operational admission → measured feedback.**

Researchers share infrastructure but retain their own inputs, state, evidence
and admission decisions. A passing implementation test, a finished model run,
a paper deployment and demonstrated trading performance are distinct results.

## Start here

- [Project instructions](AGENTS.md): working rules and document ownership.
- [Roadmap](ROADMAP.md): the whole lab, dependencies and completed milestones.
- [Current-phase checklist](TODO.md): work selected now.
- [Session handoff](HANDOFF.md): where to resume.
- [Current state and artifact index](docs/CURRENT_STATE.md): exact runtime and
  data locations, with dated observations.
- [Documentation](DOCUMENTATION.md): environment, conventions, traps and runbooks.
- [Maturity scorecard](GOALS.md): assessments supported by recorded evidence.

## Research specifications

- [ETFE — Exchange Traded Funds Expert](docs/specs/ETFE.md): SPY/QQQ/VOO
  independent expert using V7 strategies and timing with 1/5/15-minute signals
  and Alpaca options data with completed-minute VWAP references.
  [First-run roadmap](ROADMAP.md#etfe-first-run-sequence),
  [build/freeze/train acceptance](docs/specs/ETFE_FIRST_RUN.md),
  [setup and verification](docs/reference/ETFE_SETUP.md).
- [V7 research](docs/specs/MULTITIMEFRAME_RESEARCH.md) and
  [V7 archive/restore guide](docs/reference/V7_COLD_ARCHIVE_README.md): predecessor
  contracts and reproducible restoration.

## Components

Trimmed 2026-12-08 ahead of a Rust rebuild: only code that the scheduled jobs
or the kept UV/V8 research reach remains. Everything removed is recoverable
from tag `pre-cleanup-20261208`. See [CURRENT_STATE](docs/CURRENT_STATE.md).

| Component | Responsibility |
| --- | --- |
| `scripts/` | Job entry points (UV1 forward log, V8 H1 paper, V9 recorders), frozen UV1–UV3 runners, V8 builders, code-map tools |
| `nn_meta/` | Shared UV1/UV2 code, V8 universe/signals/paper logic, session calendar, configuration |
| `v3/`, `signals/`, `indicators/`, `options/`, `nn_options_signal/` | TradingView indicator ports and option-contract helpers used by V8 |
| `deploy/systemd/`, `dvc.yaml` | The six job units; lineage of the live pipelines |
| `tests/` | Regression tests for the kept code |

The FA pipeline lives in the HealysAutomation checkout (see CURRENT_STATE).

Future specialists, combinations and sizing research follow the dependencies
in the roadmap. Their existence does not make them prerequisites for every
current experiment. Negative results and rejected candidates remain useful
laboratory evidence.

## Evidence and history

[Decisions](docs/DECISIONS.md) retain why choices were made;
[experiments](docs/EXPERIMENTS.md) retain evaluated verdicts.
[Specifications](docs/specs/) describe technical contracts and
[dated reviews](docs/reviews/) explain supporting evidence.
The [documentation snapshot](handoff-history/docs-2026-09-27-before-consolidation/ARCHIVE.md)
preserves the previous onboarding text, including historical layer-1 examples.
Historical command examples require checking against the current environment
and selected task before use.
