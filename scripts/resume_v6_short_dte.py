"""Execution-only parallel overlay for an immutable short-DTE campaign.

The plan binds this file and the original scope. Frozen numerical code, symbol
receipts, stage verification, locking, and the nightly cutoff remain in use.
"""
from __future__ import annotations

import argparse
from collections import deque
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from types import SimpleNamespace


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_receipt(path):
    receipt = json.loads(Path(path).read_text())
    if not receipt.get("outputs"):
        raise ValueError(f"Empty output receipt: {path}")
    for output, digest in receipt["outputs"].items():
        if sha(output) != digest:
            raise ValueError(f"Completed output changed: {output}")


def parallel_jobs(symbols, launch, finished, *, workers, available, report, sleep=time.sleep):
    """Bound subprocesses, stop siblings on failure, and reserve host memory."""
    if not 1 <= workers <= 4 or len(symbols) != len(set(symbols)):
        raise ValueError("Expected unique symbols and one to four workers")
    pending, active = deque(symbols), {}
    try:
        while pending or active:
            for symbol, process in list(active.items()):
                code = process.poll()
                if code is None:
                    continue
                del active[symbol]
                if code:
                    raise RuntimeError(f"Symbol {symbol} exited {code}; see its worker log")
                finished(symbol)
            while pending and len(active) < workers and available():
                symbol = pending.popleft()
                active[symbol] = launch(symbol)
            report(list(active), len(pending))
            if pending or active:
                sleep(2)
    finally:
        for process in active.values():
            if process.poll() is None:
                process.terminate()
        for process in active.values():
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def build_parallel(module, scope, resources):
    base = Path(scope["base"])
    verify_receipt(base / "runs/verify-inputs.complete.json")
    completed, pending = [], []
    for symbol in scope["symbols"]:
        receipt = base / "inputs" / symbol / "complete.json"
        if receipt.exists():
            verify_receipt(receipt)
            completed.append(symbol)
        else:
            pending.append(symbol)

    def launch(symbol):
        command = [sys.executable, "-m", "scripts.v6_short_dte_campaign",
                   "--campaign", scope["campaign"], "--scope", str(base / "short_dte_scope.json"),
                   "--symbol-worker", symbol]
        with (base / "runs" / f"{symbol}.log").open("a") as log:
            return subprocess.Popen(command, cwd=base / "source",
                env=module.environment(scope, inputs=base / "inputs/planning-inputs.json"),
                stdout=log, stderr=subprocess.STDOUT)

    def finished(symbol):
        verify_receipt(base / "inputs" / symbol / "complete.json")
        completed.append(symbol)

    def available():
        import psutil
        return psutil.virtual_memory().available >= resources["reserve_memory_gib"] * 2**30

    def report(active, remaining):
        module.write(base / "runs/status.json", {
            "campaign": scope["campaign"], "stage": "build", "status": "running",
            "pilot": False, "completed_symbols": len(completed),
            "total_symbols": len(scope["symbols"]), "active_symbols": active,
            "pending_symbols": remaining, "workers": resources["workers"],
            "waiting_for_memory": bool(remaining and len(active) < resources["workers"] and not available()),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })

    parallel_jobs(pending, launch, finished, workers=resources["workers"],
                  available=available, report=report)
    module.seal_build(scope)


def load_plan(path):
    plan = json.loads(Path(path).read_text())
    if plan["schema"] != "v6-short-dte-execution-v1":
        raise ValueError("Unknown execution plan")
    if sha(__file__) != plan["launcher_sha256"] or sha(plan["scope"]) != plan["scope_sha256"]:
        raise ValueError("Execution launcher or original scope changed")
    resources = plan["resources"]
    if (not 1 <= resources["workers"] <= 4 or not 1 <= resources["threads"] <= 2
            or resources["reserve_memory_gib"] < 4 or resources["memory_max_gib"] > 24):
        raise ValueError("Execution plan exceeds reviewed resource limits")
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--campaign", required=True)
    args = parser.parse_args()
    plan = load_plan(args.plan)
    scope = json.loads(Path(plan["scope"]).read_text())
    if scope["campaign"] != args.campaign or scope["pilot"]:
        raise ValueError("Execution plan/campaign mismatch or pilot scope")
    source = Path(scope["base"]) / "source"
    sys.path.insert(0, str(source))
    os.chdir(source)
    from scripts import v6_short_dte_campaign as frozen
    if frozen.ROOT != source:
        raise ValueError("Expected original frozen orchestration module")
    original_environment, original_stage = frozen.environment, frozen.stage_run

    def environment(bound_scope, *, inputs=None):
        env = original_environment(bound_scope, inputs=inputs)
        env.update(NN_META_TRAIN_WORKERS=str(plan["resources"]["workers"]),
                   NN_META_TRAIN_THREADS=str(plan["resources"]["threads"]))
        return env

    def stage_run(bound_scope, stage):
        if stage == "build":
            return build_parallel(frozen, bound_scope, plan["resources"])
        return original_stage(bound_scope, stage)

    frozen.environment, frozen.stage_run = environment, stage_run

    def pause(signum, frame):
        raise InterruptedError("Nightly cutoff" if signum == signal.SIGALRM else "Service stopped")

    signal.signal(signal.SIGALRM, pause)
    signal.signal(signal.SIGTERM, pause)
    try:
        frozen.run(SimpleNamespace(scope=Path(plan["scope"]), campaign=args.campaign, stage=None))
    except InterruptedError as exc:
        status_path = Path(scope["base"]) / "runs/status.json"
        status = frozen.read(status_path) if status_path.exists() else {}
        frozen.write(status_path, {**status, "campaign": args.campaign, "status": "paused",
            "reason": str(exc), "updated_at": datetime.now(timezone.utc).isoformat()})


if __name__ == "__main__":
    main()
