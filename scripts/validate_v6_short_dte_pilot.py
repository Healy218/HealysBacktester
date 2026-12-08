"""Bounded offline pilot of actual contracts, ticks, roll legs and cash labels.

Uses the first two frozen SPY/MA proposals and five short targets. Reads only
hash-verified retained inputs; creates separate evidence, never trains/fetches.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from nn_meta.decision_contracts import DecisionContractSelector, SHORT_DTE_POLICY
from nn_meta.short_dte import audit_attempts, design
from v3.flatfiles import FlatFilesProvider
from options.execution import Execution, execute_trade_returns
from scripts.v6_short_dte_campaign import ROOT, read, write, sha, inherited_captures


def pilot(output):
    if output.exists():
        raise ValueError("use a fresh pilot evidence directory")
    cache = ROOT / "nn_meta/data_candidates/audit-repair-20260905-final/cache"
    seal = read(cache / "repair_manifest.json")["sealed_cache_sha256"]
    verified = {}

    def verify(relative):
        path = cache / relative
        if relative not in seal or sha(path) != seal[relative]:
            raise ValueError(f"pilot raw input hash mismatch: {relative}")
        verified[str(path)] = seal[relative]

    for relative in ("universe.parquet", "underlying_15m_raw.parquet"):
        verify(relative)
    parent = ROOT / "nn_meta/campaigns/v6-cash-repair-20260913/v6"
    path = parent / "artifacts/meta_rows/SPY.parquet"
    expected = read(parent / "continuation_scope.json")["inputs"][str(path.relative_to(ROOT))]
    if sha(path) != expected:
        raise ValueError("parent pilot proposal rows changed")
    rows = pd.read_parquet(path)
    cases = rows[(rows.strategy == "ma") & (rows.dte == 1)].head(2)
    raw_frame = pd.read_parquet(cache / "underlying_15m_raw.parquet", filters=[("symbol", "==", "SPY")])
    raw = raw_frame.set_index("timestamp").Close
    raw.index = pd.DatetimeIndex(raw.index)
    if raw.index.tz is not None:
        raw.index = raw.index.tz_convert("UTC").tz_localize(None)
    raw.attrs["price_basis"] = "raw"

    from functools import lru_cache

    class VerifiedProvider(FlatFilesProvider):
        @lru_cache(maxsize=40)
        def _day(self, day):
            relative = f"flatfiles_15m/{day}.parquet"
            if not (cache / relative).exists():
                return None
            verify(relative)
            frame = pd.read_parquet(cache / relative)
            return frame.loc[frame.occ.str.startswith("SPY")].copy()

        def get_contract_bars(self, occ_symbol, start, end, interval):
            relative = f"bars_15m/{occ_symbol}.parquet"
            if (cache / relative).exists():
                verify(relative)
            return super().get_contract_bars(occ_symbol, start, end, interval)

    output.mkdir(parents=True, exist_ok=False)
    provider = VerifiedProvider(universe_parquet=cache / "universe.parquet", allow_fetch=True,
        flatfiles_dir=cache / "flatfiles_15m", bars_cache_dir=output / "provider", bars_readonly_cache_dirs=(cache,))
    selector = DecisionContractSelector(provider, policy=SHORT_DTE_POLICY)
    requests, executions = [], []
    trades = [(r.entry_ts, r.exit_ts, r.direction) for r in cases.itertuples()]
    for dte in [1, 2, 4, 5, 7]:
        for i, row in enumerate(cases.itertuples()):
            requests.append(selector.request("SPY", signal_bar_open=pd.Timestamp(row.entry_ts).tz_localize("UTC"),
                right="P" if row.direction else "C", raw_spot=float(raw.loc[row.entry_ts]), target_dte=dte,
                consumer_ids=[f"SPY:ma:{i}:{dte}"]))
        ex = Execution("SPY", "15m", "2024-09-10", provider, {"DECISION_CHAIN_POLICY": SHORT_DTE_POLICY})
        records, _ = execute_trade_returns(ex, trades, raw, raw.index, dte, collect_marks=True)
        for record in records:
            checked = audit_attempts(record["selection_audit"], net_return=record["net_return"],
                gross_return=record["gross_return"], expected_fills=record["n_fills"])
            executions.append({"target_dte": dte, "trade_idx": record["trade_idx"],
                "attempts": record["selection_audit"], "cash_check": checked})
    from nn_meta import option_tick_dataset as ticks
    from scripts.materialize_v6_tick_store import materialize
    from scripts.plan_v6_option_requests import _root_aliases
    original_path = ROOT / "nn_meta/expanded_inputs/v6-local-20260906/full-run/final-inputs.json"
    if sha(original_path) != original_path.with_suffix(".sha256").read_text().strip():
        raise ValueError("parent expanded manifest changed")
    original = read(original_path)
    write(output / "requests.json", requests)
    write(output / "selection.json", {"design": design(), "parent_rows_sha256": expected,
        "verified_inputs": verified, "cases": 2, "targets": [1, 2, 4, 5, 7]})
    (output / "materializer-source.txt").write_bytes((ROOT / "scripts/materialize_v6_tick_store.py").read_bytes())
    task = ticks.create_task_manifest(requests, selection_reference_paths=[output / "requests.json",
        output / "selection.json", output / "materializer-source.txt"],
        feature_policy=original["tick_feature_policy"], root_aliases=_root_aliases(requests))
    captures = set()
    for identity in inherited_captures(original["symbols"]["SPY"]):
        p = read(Path(identity["directory"]) / "manifest.json")["plan"]
        if any(r["contract"] in p["contracts"] and p["start_ns"] <= r["window_start_ns"]
               and r["window_end_ns"] <= p["end_ns"] for r in requests if r["contract"]):
            ticks._verify_capture_identity(identity)
            captures.add(Path(identity["directory"]))
    manifest = materialize(task, sorted(captures), output / "tick-store")
    ticks.load_feature_store(output / "tick-store", expected_task_sha256=task["task_sha256"],
                             expected_store_sha256=manifest["store_sha256"])
    for path, digest in verified.items():
        if sha(path) != digest:
            raise ValueError("pilot input changed during verification")
    report = {"passed": True, "scope": "two retained SPY/MA proposals; selector, tick materialization and execution only",
        "full_feature_build_validated": False, "training_started": False, "network_requests": 0,
        "local_contract_materializations": provider.cache_counts["materialized"],
        "requests": len(requests), "selected_requests": sum(r["contract"] is not None for r in requests),
        "tick_rows": manifest["row_count"], "executions": executions, "verified_inputs": verified}
    write(output / "report.json", report)
    return {k: v for k, v in report.items() if k not in ("executions", "verified_inputs")}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", required=True, type=Path)
    print(pilot(ap.parse_args().output))
