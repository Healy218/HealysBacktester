"""Prepare and run an isolated actual-1–9-DTE V6 research campaign.

Preview is read-only. --prepare freezes source/configuration and writes units;
--run resumes the requested stages. No command installs units, deploys models,
or sends notifications. Tick downloads require --allow-capture at preparation.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from scripts.research_local import name, campaign_lock, SOURCE_TREES, RUNTIME_PACKAGES

ROOT = Path(__file__).resolve().parents[1]
STAGES = ("verify-inputs", "build", "assemble", "audit", "train")
PARENT = "v6-cash-repair-20260913"
EXPANDED_PARENT = "v6-local-20260906"
CANDIDATE = "audit-repair-20260905-final"


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    from nn_meta.v6_expansion import sha256
    return sha256(path)


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n")
    tmp.replace(path)


def runtime():
    return {"python": sys.version, "packages": {p: metadata.version(p) for p in RUNTIME_PACKAGES}}


def source_files(root):
    """Copy code and literal indicator references; exclude state, data and secrets."""
    result = []
    for tree in (*SOURCE_TREES, "scripts"):
        for directory, folders, files in os.walk(root / tree):
            folders[:] = [f for f in folders if not f.startswith((".", "artifacts", "data_cache", "model_final", "reports"))
                          and f not in {"campaigns", "runs", "expanded_inputs", "data_candidates", "validation",
                                        "__pycache__", "feeds", "v6_server"}]
            for filename in files:
                p = Path(directory) / filename
                if p.suffix == ".py" or "tradingview_sources" in p.parts and p.suffix in (".pine", ".json"):
                    result.append(p)
    result += [root / n for n in ("requirements.txt", "requirements.lock.txt") if (root / n).is_file()]
    result += [root / "docs/specs/tradingview-boost-snapshot-2026-09-05.json"] if (root / "docs/specs/tradingview-boost-snapshot-2026-09-05.json").is_file() else []
    result += list((root / "v3/artifacts/universe_pit").glob("*.json"))
    return sorted(result)


def environment(scope, *, inputs=None):
    repo, base = Path(scope["research_root"]), Path(scope["base"])
    inputs = Path(inputs or base / "inputs/final-inputs.json")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NN_META_", "TF_"))}
    env.update(NN_META_POOL="v6", NN_META_CAMPAIGN=scope["campaign"], NN_META_SHORT_DTE="1",
        NN_META_RESEARCH_ROOT=str(repo / "nn_meta"), NN_META_DATA_CANDIDATE=CANDIDATE,
        NN_META_V6_EXPANDED="1", NN_META_V6_PARITY_POLICY="deferred",
        NN_META_V6_INPUTS=str(inputs), NN_META_V6_INPUTS_SHA256=sha(inputs),
        NN_META_STREAM_ASSEMBLY="1", NN_META_PREPARED_TRAINING="1",
        NN_META_TRAIN_WORKERS="1", NN_META_TRAIN_THREADS="2",
        OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", NUMBA_NUM_THREADS="1",
        TF_NUM_INTRAOP_THREADS="2", TF_NUM_INTEROP_THREADS="1", CUDA_VISIBLE_DEVICES="-1",
        TF_CPP_MIN_LOG_LEVEL="2", PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1",
        MPLCONFIGDIR=str(base / "runs/matplotlib"), NUMBA_CACHE_DIR=str(base / "runs/numba"),
        PYTHONPATH=str(base / "source"))
    return env


def unit_files(scope):
    """Bounded service, including an optional first-day early start."""
    from scripts.install_v6_forward import quote
    base, repo = Path(scope["base"]), Path(scope["research_root"])
    command = [repo / "venv/bin/python", "-m", "scripts.v6_short_dte_campaign",
               "--campaign", scope["campaign"], "--scope", base / "short_dte_scope.json", "--run"]
    prefix = f'healys-{scope["campaign"]}'
    runtime_hours = 24 if scope.get("resources", {}).get("initial_start_utc") else 10
    service = f'''[Unit]
Description=Separate actual 1-9 DTE V6 research: {scope['campaign']}
After=network-online.target

[Service]
Type=exec
WorkingDirectory={base / 'source'}
Environment=PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ExecStart={quote(command)}
Nice=15
CPUQuota=200%
MemoryHigh=7G
MemoryMax=8G
MemorySwapMax=0
OOMPolicy=stop
KillMode=control-group
TimeoutStopSec=30
RuntimeMaxSec={runtime_hours}h
StandardOutput=append:{base / 'runs/service.log'}
StandardError=inherit
UMask=0077
'''
    timer = f'''[Unit]
Description=Run {scope['campaign']} outside market scans and morning refresh

[Timer]
OnCalendar=*-*-* 22:30:00 UTC
AccuracySec=1s
Persistent=false
Unit={prefix}.service

[Install]
WantedBy=timers.target
'''
    watcher = [repo / "venv/bin/python", "-m", "scripts.watch_v6_progress",
               "--root", repo, "--campaign", scope["campaign"]]
    watch_service = f'''[Unit]
Description=Observe exact short-DTE campaign {scope['campaign']}

[Service]
Type=oneshot
WorkingDirectory={base / 'source'}
ExecStart={quote(watcher)}
MemoryMax=512M
TimeoutStartSec=45
UMask=0077
'''
    watch_timer = f'''[Unit]
Description=Short-DTE campaign progress; no Telegram messages

[Timer]
OnCalendar=*-*-* *:00/5:00
Persistent=false
Unit={prefix}-progress.service

[Install]
WantedBy=timers.target
'''
    return {prefix + ".service": service, prefix + ".timer": timer,
            prefix + "-progress.service": watch_service, prefix + "-progress.timer": watch_timer}


def prepare(args):
    from nn_meta.short_dte import design
    repo = ROOT
    base = repo / "nn_meta/campaigns" / args.campaign / "v6"
    if base.exists() or args.campaign in (PARENT, EXPANDED_PARENT):
        raise ValueError("preparation requires a fresh campaign; resume with --scope")
    parent = repo / "nn_meta/campaigns" / PARENT / "v6"
    parent_scope = read(parent / "continuation_scope.json")
    parent_spec = parent / "artifacts/baseline_spec.json"
    if sha(parent_spec) != parent_scope["inputs"][str(parent_spec.relative_to(repo))]:
        raise ValueError("control baseline differs from its repaired campaign anchor")
    original = repo / "nn_meta/expanded_inputs" / EXPANDED_PARENT / "full-run/final-inputs.json"
    original_hash = original.with_suffix(".sha256").read_text().strip()
    if sha(original) != original_hash:
        raise ValueError("original expanded manifest changed")
    spec, context = read(parent_spec), read(original)
    symbols = sorted(spec["symbols"])
    if args.pilot:
        symbols = ["SPY"]
    elif args.symbols:
        raise ValueError("full campaigns retain every frozen symbol; use --pilot for bounded development")
    scope = {"schema": "v6-short-dte-campaign-v1", "campaign": args.campaign, "base": str(base),
        "research_root": str(repo), "parent": PARENT, "parent_spec": str(parent_spec),
        "original_inputs": str(original), "symbols": symbols, "pilot": args.pilot,
        # The first 13 SPY MA proposals predate usable PIT membership. Include
        # the next three as well so the pilot exercises actual final assembly.
        "pilot_signal_cap": 16 if args.pilot else None, "allow_capture": args.allow_capture,
        "design": design(), "runtime": runtime(), "resources": {"workers": 1, "threads": 2,
            "memory_max_gib": 8, "schedule_utc": "22:30–08:30", "live_services_modified": False},
        "anchors": {str(parent_spec): sha(parent_spec), str(original): original_hash,
                    str(parent / "continuation_scope.json"): sha(parent / "continuation_scope.json")}}
    if not args.prepare:
        return {"preview": True, "campaign": args.campaign, "symbols": len(symbols),
                "pilot": args.pilot, "stages": STAGES, "design": scope["design"], "resources": scope["resources"]}
    if args.start_now:
        scope["resources"]["initial_start_utc"] = datetime.now(timezone.utc).isoformat()
        scope["resources"]["schedule_utc"] = "start immediately today; then 22:30–08:30"
    # Anchors for the unchanged comparison dataset/marks come from completed assembly.
    receipt = read(parent / "runs/continuation/assemble.json")
    for rel, digest in receipt["outputs"].items():
        scope["anchors"][str(repo / rel)] = digest
    cache = repo / "nn_meta/data_candidates" / CANDIDATE / "cache"
    repair = cache / "repair_manifest.json"
    scope["anchors"][str(repair)] = sha(repair)
    scope["raw_cache"] = str(cache)
    scope["raw_seal"] = read(repair)["sealed_cache_sha256"]
    for p in (repo / "v3/artifacts/universe_pit").rglob("*.json"):
        scope["anchors"][str(p)] = sha(p)
    sources = source_files(repo)
    scope["sources"] = {str(p.relative_to(repo)): sha(p) for p in sources}
    scope["git_head"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    base.mkdir(parents=True, exist_ok=False)
    (base / "runs").mkdir()
    for source in sources:
        target = base / "source" / source.relative_to(repo)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if sha(target) != scope["sources"][str(source.relative_to(repo))]:
            raise ValueError("source changed while snapshotting")
    context["selection_policy"] = scope["design"]["selection_policy"]
    context["feature_contract_version"] += "-actual-1-9-v1"
    context["symbols"] = {s: context["symbols"][s] for s in symbols}
    for entry in context["symbols"].values():
        # All option windows will be reselected and rematerialized under this scope.
        entry["tick_store"] = None
    context["context_references"].append({"path": str(parent_spec), "sha256": sha(parent_spec)})
    write(base / "inputs/planning-inputs.json", context)
    scope["anchors"][str(base / "inputs/planning-inputs.json")] = sha(base / "inputs/planning-inputs.json")
    write(base / "short_dte_scope.json", scope)
    for filename, content in unit_files(scope).items():
        target = base / "units" / filename
        target.parent.mkdir(exist_ok=True)
        target.write_text(content)
    return {"prepared": True, "scope": str(base / "short_dte_scope.json"),
            "symbols": len(symbols), "pilot": args.pilot, "started": False}


def verify(scope, *, raw=False):
    base = Path(scope["base"])
    if runtime() != scope["runtime"]:
        raise ValueError("campaign dependencies changed")
    for relative, digest in scope["sources"].items():
        if sha(base / "source" / relative) != digest:
            raise ValueError(f"source snapshot changed: {relative}")
    for path, digest in scope["anchors"].items():
        if sha(path) != digest:
            raise ValueError(f"bound campaign input changed: {path}")
    if raw:
        for number, (relative, digest) in enumerate(scope["raw_seal"].items(), 1):
            if sha(Path(scope["raw_cache"]) / relative) != digest:
                raise ValueError(f"sealed raw cache changed: {relative}")
            if number % 5000 == 0:
                print(json.dumps({"verified_raw_files": number}), flush=True)


def inherited_captures(entry):
    """Verify old manifest anchor, then reuse only raw capture bytes, never old rows."""
    from nn_meta import option_tick_dataset as ticks
    directory = Path(entry["tick_store"]["directory"])
    manifest = read(directory / "manifest.json")
    if (manifest["store_sha256"] != entry["tick_store"]["store_sha256"] or
            ticks._hash({k: v for k, v in manifest.items() if k != "store_sha256"}) != manifest["store_sha256"]):
        raise ValueError("parent tick-store manifest differs from the frozen input anchor")
    return manifest["captures"]


def build_symbol(scope, symbol):
    from nn_meta import config, baseline, option_tick_dataset as ticks
    from nn_meta.decision_contracts import DecisionContractSelector, SHORT_DTE_POLICY
    from nn_meta.price_basis import load_raw_close_15m
    from nn_meta.providers import get_provider
    from nn_meta.v6_expansion import from_environment
    from nn_meta.weekly_expiry import dte_grid_for
    from nn_meta.short_dte import audit_rows
    from scripts.plan_v6_option_requests import _root_aliases
    from scripts.materialize_v6_tick_store import materialize
    from scripts.run_v6_tick_capture import capture_one
    import pandas as pd
    base = Path(scope["base"])
    output = base / "inputs" / symbol
    output.mkdir(parents=True, exist_ok=True)
    spec = read(scope["parent_spec"])
    entry = deepcopy(spec["symbols"][symbol])
    if scope["pilot"]:
        entry["strategies"] = {"ma": entry["strategies"]["ma"]}
        config.MAX_SIGNALS_PER_NAME = scope["pilot_signal_cap"]
    bars = baseline.load_underlying_15m(symbol)
    raw = load_raw_close_15m(symbol, index=bars.index)
    provider = get_provider(allow_fetch=True)  # FlatFilesProvider: local archives only.
    selector = DecisionContractSelector(provider, policy=SHORT_DTE_POLICY)
    requests, selections = [], []
    for strategy, item in entry["strategies"].items():
        trades = baseline.propose_trades(bars, strategy, item["params"], config.WINDOW_START, config.WINDOW_END)
        for dte in dte_grid_for(symbol, spec):
            for i, (stamp, _, direction) in enumerate(trades[:config.MAX_SIGNALS_PER_NAME]):
                stamp = pd.Timestamp(stamp)
                stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
                req = selector.request(symbol, signal_bar_open=stamp, right="P" if direction else "C",
                    raw_spot=float(raw.loc[stamp.tz_localize(None)]), target_dte=dte,
                    consumer_ids=[f"{symbol}:{strategy}:{i}:{dte}"])
                requests.append(req)
                selections.append({"consumer": req["consumer_ids"][0], **selector.last_selection})
    write(output / "requests.json", requests)
    write(output / "selection.json", selections)
    materializer_source = output / "materializer-source.txt"
    materializer_source.write_bytes((ROOT / "scripts/materialize_v6_tick_store.py").read_bytes())
    context = read(base / "inputs/planning-inputs.json")
    task = ticks.create_task_manifest(requests, selection_reference_paths=[
        output / "requests.json", output / "selection.json", base / "short_dte_scope.json", materializer_source],
        feature_policy=context["tick_feature_policy"], root_aliases=_root_aliases(requests),
        allow_empty=not requests)
    store = output / "store"
    if not store.exists():
        old = read(scope["original_inputs"])["symbols"][symbol]
        identities = inherited_captures(old)
        retained, missing = {}, []
        by_contract = {}
        for identity in identities:
            report = read(Path(identity["directory"]) / "manifest.json")
            for contract in report["plan"]["contracts"]:
                by_contract.setdefault(contract, []).append((identity, report["plan"]))
        for req in task["requests"]:
            if req["status"] == "unselected":
                continue
            matches = [(i, p) for i, p in by_contract.get(req["contract"], [])
                       if p["start_ns"] <= req["window_start_ns"] and req["window_end_ns"] <= p["end_ns"]]
            if len(matches) > 1:
                raise ValueError("ambiguous inherited raw capture coverage")
            if matches:
                identity, _ = matches[0]
                retained[identity["directory"]] = identity
            else:
                missing.append(req)
        write(output / "missing-captures.json", missing)
        if missing and not scope["allow_capture"]:
            raise ValueError(f"{symbol}: {len(missing)} missing tick windows; see missing-captures.json")
        captures = []
        for directory, identity in retained.items():
            ticks._verify_capture_identity(identity)
            captures.append(Path(directory))
        if missing:
            from dotenv import load_dotenv
            load_dotenv(Path(scope["research_root"]) / ".env")
            for req in missing:
                captures.append(capture_one({"contracts": [req["contract"]],
                    "start_ns": req["window_start_ns"], "end_ns": req["window_end_ns"]}, output / "captures"))
        attempts = output / "store-attempts"
        attempts.mkdir(exist_ok=True)
        attempt = attempts / f"attempt-{len(list(attempts.iterdir())):04d}"
        manifest = materialize(task, sorted(set(captures)), attempt)
        ticks.load_feature_store(attempt, expected_task_sha256=task["task_sha256"],
                                 expected_store_sha256=manifest["store_sha256"])
        attempt.replace(store)
    else:
        manifest = read(store / "manifest.json")
    ticks.load_feature_store(store, expected_task_sha256=task["task_sha256"],
                             expected_store_sha256=manifest["store_sha256"])
    context["symbols"][symbol]["tick_store"] = {"directory": str(store),
        "task_sha256": task["task_sha256"], "store_sha256": manifest["store_sha256"]}
    write(output / "inputs.json", context)
    config.V6_INPUTS, config.V6_INPUTS_SHA256 = str(output / "inputs.json"), sha(output / "inputs.json")
    from_environment.cache_clear()
    from nn_meta import build_meta_dataset as builder
    marks = []
    rows = builder.build_symbol_rows(symbol, entry, provider, marks_sink=marks,
        dte_grid=dte_grid_for(symbol, spec), partial_dir=None)
    audit = audit_rows(rows) if not rows.empty else []
    from nn_meta.mark_stream import validate_mark_stream, PERSISTED_COLUMNS
    frame = validate_mark_stream(pd.concat(marks, ignore_index=True)) if marks else pd.DataFrame({k: [] for k in PERSISTED_COLUMNS})
    for directory, frame_to_save in (("meta_rows", rows), ("meta_marks", frame)):
        path = config.ARTIFACTS / directory / f"{symbol}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        frame_to_save.to_parquet(tmp, index=False)
        tmp.replace(path)
    write(output / "audit.json", {"symbol": symbol, "rows": len(rows), "attempt_funnel": audit,
                                  "tick_windows": len(task["requests"]), "raw_returns_capped": False})
    outputs = [output / n for n in ("inputs.json", "audit.json", "requests.json", "selection.json")]
    outputs += [config.ARTIFACTS / d / f"{symbol}.parquet" for d in ("meta_rows", "meta_marks")]
    write(output / "complete.json", {"outputs": {str(p): sha(p) for p in outputs}})


def seal_build(scope):
    from nn_meta import config, baseline, build_meta_dataset as builder
    from nn_meta.feature_contract import CONTRACT_VERSION
    from nn_meta.short_dte import proposal_spec
    from nn_meta.weekly_expiry import dte_grid_for
    base = Path(scope["base"])
    context = read(base / "inputs/planning-inputs.json")
    parent = read(scope["parent_spec"])
    parent["symbols"] = {s: parent["symbols"][s] for s in scope["symbols"]}
    for symbol in scope["symbols"]:
        receipt = read(base / "inputs" / symbol / "complete.json")
        for path, digest in receipt["outputs"].items():
            if sha(path) != digest:
                raise ValueError("completed symbol output changed")
        context["symbols"][symbol] = read(base / "inputs" / symbol / "inputs.json")["symbols"][symbol]
    write(base / "inputs/final-inputs.json", context)
    config.V6_INPUTS = str(base / "inputs/final-inputs.json")
    config.V6_INPUTS_SHA256 = sha(config.V6_INPUTS)
    spec = proposal_spec(parent, inputs_sha256=config.V6_INPUTS_SHA256,
        config_hash=baseline._config_hash(), feature_contract=CONTRACT_VERSION, execution=config.EXEC_CONFIG)
    if scope["pilot"]:
        spec["symbols"]["SPY"]["strategies"] = {"ma": spec["symbols"]["SPY"]["strategies"]["ma"]}
    write(config.BASELINE_SPEC_JSON, spec)
    for symbol in scope["symbols"]:
        builder._write_provenance(config.ARTIFACTS / "meta_rows" / f"{symbol}.parquet",
                                 builder._provenance(spec["symbols"][symbol], dte_grid_for(symbol, spec)))


def check_nightly_window(now=None, *, initial_start_utc=None):
    now = now or datetime.now(timezone.utc)
    initial = datetime.fromisoformat(initial_start_utc) if initial_start_utc else None
    if initial is not None and (initial.tzinfo is None or initial.utcoffset().total_seconds() != 0):
        raise ValueError("initial start must have an explicit UTC timezone")
    early_start = initial is not None and initial.date() == now.date() and initial <= now
    minute = now.hour * 60 + now.minute
    if not (early_start or minute >= 22 * 60 + 30 or minute < 8 * 60 + 30):
        raise ValueError("full campaign runs only 22:30–08:30 UTC; preserve paper scans and data refresh")
    until = now.replace(hour=8, minute=30, second=0, microsecond=0)
    if minute >= 8 * 60 + 30:
        from datetime import timedelta
        until += timedelta(days=1)
    return max(1, int((until - now).total_seconds()))


def run(args):
    scope = read(args.scope)
    base = Path(scope["base"])
    expected_base = Path(scope["research_root"]) / "nn_meta/campaigns" / args.campaign / "v6"
    if (scope["campaign"] != args.campaign or base != expected_base
            or Path(args.scope).absolute() != base / "short_dte_scope.json"):
        raise ValueError("scope/campaign identity mismatch")
    if ROOT != base / "source":
        # Always dispatch through frozen source, including on developer pilots.
        command = [Path(scope["research_root"]) / "venv/bin/python", "-m", "scripts.v6_short_dte_campaign",
            "--campaign", args.campaign, "--scope", args.scope, "--run"]
        if args.stage:
            command += ["--stage", args.stage]
        return subprocess.run(list(map(str, command)), cwd=base / "source", check=True,
                              env=environment(scope, inputs=base / "inputs/planning-inputs.json")).returncode
    if not scope["pilot"]:
        # The service cgroup controls all children. Refuse an unbounded full run.
        cgroup = Path("/proc/self/cgroup").read_text()
        if f"healys-{args.campaign}.service" not in cgroup:
            raise ValueError("full run requires its generated bounded systemd service")
        import signal
        signal.alarm(check_nightly_window(initial_start_utc=scope["resources"].get("initial_start_utc")))
    os.environ.update(environment(scope, inputs=base / "inputs/planning-inputs.json"))
    stages = [args.stage] if args.stage else list(STAGES)
    if scope["pilot"] and "train" in stages:
        if args.stage == "train":
            raise ValueError("pilot samples cannot train or publish a model")
        stages.remove("train")
    with campaign_lock(base / "runs/.short-dte.lock"):
        # Revalidate immutable inputs on every resume, including after a reboot.
        verify(scope, raw=True)
        for stage in stages:
            path = base / "runs" / (stage + ".complete.json")
            if path.exists():
                for output, digest in read(path)["outputs"].items():
                    if sha(output) != digest:
                        raise ValueError(f"completed {stage} output changed")
                continue
            status = {"campaign": args.campaign, "status": "running", "stage": stage,
                      "updated_at": datetime.now(timezone.utc).isoformat(), "pilot": scope["pilot"]}
            write(base / "runs/status.json", status)
            try:
                stage_run(scope, stage)
                outputs = stage_outputs(scope, stage)
                write(path, {"stage": stage, "outputs": {str(p): sha(p) for p in outputs}})
            except BaseException as exc:
                write(base / "runs/status.json", {**status, "status": "failed", "error": str(exc)})
                raise
        write(base / "runs/status.json", {"campaign": args.campaign, "status": "complete" if not args.stage else "stage_complete",
            "stage": stages[-1], "pilot": scope["pilot"], "research_only": True,
            "updated_at": datetime.now(timezone.utc).isoformat()})


def stage_outputs(scope, stage):
    base = Path(scope["base"])
    if stage == "verify-inputs":
        return [base / "short_dte_scope.json"]
    if stage == "build":
        return [base / "inputs/final-inputs.json", base / "artifacts/baseline_spec.json",
                *sorted((base / "artifacts/meta_rows").glob("*")), *sorted((base / "artifacts/meta_marks").glob("*.parquet")),
                *sorted((base / "inputs").glob("*/complete.json"))]
    if stage == "assemble":
        return sorted((base / "artifacts").glob("meta_dataset*"))
    if stage == "audit":
        return [base / "reports/dte-audit.json"]
    return [p for folder in ("model_final", "reports/training")
            for p in sorted((base / folder).rglob("*")) if p.is_file()]


def stage_run(scope, stage):
    base = Path(scope["base"])
    for prerequisite in STAGES[:STAGES.index(stage)]:
        receipt = base / "runs" / (prerequisite + ".complete.json")
        if not receipt.exists():
            raise ValueError(f"{prerequisite} must complete before {stage}")
        for output, digest in read(receipt)["outputs"].items():
            if sha(output) != digest:
                raise ValueError(f"{prerequisite} output changed before {stage}")
    if stage == "verify-inputs":
        return
    if stage == "build":
        for symbol in scope["symbols"]:
            receipt = base / "inputs" / symbol / "complete.json"
            if receipt.exists():
                for path, digest in read(receipt)["outputs"].items():
                    if sha(path) != digest:
                        raise ValueError("completed symbol bytes changed")
                continue
            command = [sys.executable, "-m", "scripts.v6_short_dte_campaign", "--campaign", scope["campaign"],
                       "--scope", str(base / "short_dte_scope.json"), "--symbol-worker", symbol]
            with (base / "runs" / f"{symbol}.log").open("a") as log:
                subprocess.run(command, env=environment(scope, inputs=base / "inputs/planning-inputs.json"),
                               stdout=log, stderr=subprocess.STDOUT, check=True)
        seal_build(scope)
        return
    os.environ.update(environment(scope))
    if stage == "assemble":
        subprocess.run([sys.executable, "-m", "nn_meta.build_meta_dataset", "--assemble", "--membership"], check=True)
    elif stage == "audit":
        import pandas as pd
        from nn_meta.short_dte import audit_rows
        summaries = {}
        for symbol in scope["symbols"]:
            rows = pd.read_parquet(base / "artifacts/meta_rows" / f"{symbol}.parquet")
            summaries[symbol] = {"rows": len(rows), "funnel": audit_rows(rows) if not rows.empty else []}
        write(base / "reports/dte-audit.json", {"passed": True, "symbols": summaries, "pilot": scope["pilot"]})
    elif stage == "train":
        if not (base / "runs/audit.complete.json").exists():
            raise ValueError("entry/roll/fill audit must pass before training")
        subprocess.run([sys.executable, "-m", "scripts.train_v6_short_dte", "--scope", str(base / "short_dte_scope.json")], check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--campaign", required=True, type=name)
    ap.add_argument("--scope", type=Path)
    ap.add_argument("--symbols", help=argparse.SUPPRESS)
    ap.add_argument("--pilot", action="store_true", help="SPY/MA, first 16 signals including PIT members; never trains")
    ap.add_argument("--allow-capture", action="store_true", help="freeze permission to fetch missing historical tick windows")
    ap.add_argument("--start-now", action="store_true", help="at preparation, authorize an immediate first-day start; retain 08:30 UTC cutoff")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--prepare", action="store_true")
    group.add_argument("--run", action="store_true")
    ap.add_argument("--stage", choices=STAGES)
    ap.add_argument("--symbol-worker", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.start_now and not args.prepare:
        ap.error("--start-now requires --prepare; the exception must be frozen in a fresh scope")
    if args.symbol_worker:
        scope = read(args.scope)
        if ROOT != Path(scope["base"]) / "source" or args.symbol_worker not in scope["symbols"]:
            raise ValueError("symbol worker must use the bound source/symbol scope")
        build_symbol(scope, args.symbol_worker)
    elif args.run:
        if not args.scope:
            ap.error("--run requires --scope")
        run(args)
    else:
        print(json.dumps(prepare(args), indent=2))


if __name__ == "__main__":
    main()
