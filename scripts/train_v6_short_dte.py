"""Fixed-policy GBT training and audited baseline comparison for short V6.

One predeclared configuration: the deployed GBT/Huber architecture, EV .05,
no drawdown brake. Historical folds are revalidation, never fresh holdout.
Research members are retained even when eligibility fails; nothing deploys.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.v6_short_dte_campaign import read, write, sha

POLICY_COLUMNS = ["symbol", "strategy", "trade_idx", "dte", "entry_ts", "exit_ts", "entry_date",
    "executed", "net_return", "gross_return", "fill_entry_ts", "fill_exit_ts", "fill_lag_s",
    "n_fills", "n_rolls", "contract", "expiration", "entry_premium", "label_excess"]


def selection_funnel(rows, probabilities, ev, *, threshold=.05):
    """Retain every prediction and classify each threshold/variant/allocation decision."""
    from nn_meta.v4_evaluate import _candidate_rows, _selected_rows
    from nn_meta.mark_stream import stable_trade_id
    if len(rows) != len(ev) or len(rows) != len(probabilities):
        raise ValueError("prediction/row length mismatch")
    result = rows[[c for c in POLICY_COLUMNS if c in rows]].copy().reset_index(drop=True)
    result["trade_id"] = stable_trade_id(result)
    result["probability_excess"] = probabilities
    result["predicted_ev"] = ev
    expirations = pd.to_datetime(result.expiration)
    if "decision_contract" in rows:
        from options.data.provider import parse_occ_symbol
        expirations = pd.to_datetime(rows.decision_contract.map(
            lambda value: parse_occ_symbol(value)[1] if isinstance(value, str) else None))
    result["actual_dte"] = ((expirations -
        (pd.to_datetime(result.entry_ts) + pd.Timedelta(minutes=15)).dt.normalize()).dt.days)
    finite = np.isfinite(ev) & np.isfinite(probabilities)
    filled = rows.executed & rows.net_return.notna()
    result["stage"] = "unfilled"
    result.loc[filled & ~finite, "stage"] = "nonfinite_prediction"
    result.loc[filled & finite, "stage"] = "below_ev_threshold"
    passed = filled & finite & (ev >= threshold)
    result.loc[passed, "stage"] = "lost_dte_comparison"
    candidates = _candidate_rows(rows.loc[filled & finite].copy(), np.asarray(ev)[filled & finite], "ev", threshold)
    selected = _selected_rows(candidates, "ev", dd_brake=None)
    candidate_ids, selected_ids = set(stable_trade_id(candidates)), set(stable_trade_id(selected))
    result.loc[result.trade_id.isin(candidate_ids), "stage"] = "allocation_rejected"
    result.loc[result.trade_id.isin(selected_ids), "stage"] = "allocated"
    result["allocation_reason"] = None
    for index, row in result[result.stage == "allocation_rejected"].iterrows():
        prior = selected[(selected.entry_ts < row.entry_ts) & (selected.exit_ts > row.entry_ts)]
        same_time = selected[selected.entry_ts == row.entry_ts]
        if row.symbol in set(prior.symbol):
            reason = "symbol_already_open"
        elif len(prior) >= 5:
            reason = "five_slots_occupied"
        elif row.symbol in set(same_time.symbol):
            reason = "symbol_selected_at_same_signal"
        else:
            reason = "higher_ev_at_same_signal"
        result.loc[index, "allocation_reason"] = reason
    return result, selected


def ledger_report(rows, predictions, marks_path, *, mode, threshold):
    from nn_meta import config
    from nn_meta.v4_evaluate import _candidate_rows, _selected_rows, _ledger_policy_metrics, BASE_COSTS
    from nn_meta.mark_stream import stable_trade_id, load_mark_stream, execution_frames
    from nn_meta.execution_validation import checked_ledger
    selected = _selected_rows(_candidate_rows(rows, predictions, mode, threshold), mode, dd_brake=None)
    marks = load_mark_stream(marks_path, trade_ids=stable_trade_id(selected))
    metrics = _ledger_policy_metrics(rows, predictions, mode, threshold, marks, dd_brake=None)
    if not selected.empty:
        trades, prices = execution_frames(selected, marks)
        checked, curve = checked_ledger(trades, prices, max_concurrent=config.MAX_CONCURRENT,
            position_fraction=config.PORTFOLIO_FRACTION, costs=BASE_COSTS, allow_unfunded=True)
    else:
        checked, curve = {"independent_ledger_match": True}, pd.DataFrame()
    metrics.update({k: v for k, v in checked.items() if k.startswith("independent_")})
    return metrics, curve


def compare(rows, probabilities, ev, control, control_spec, *, marks, control_marks, output):
    from nn_meta.select_meta import frozen_mask
    from nn_meta.v4_evaluate import _passes_gate
    funnel, selected = selection_funnel(rows, probabilities, ev)
    output.mkdir(parents=True, exist_ok=True)
    funnel.to_parquet(output / "selection-funnel.parquet", index=False)
    grouped = funnel.groupby(["dte", "actual_dte", "stage"], dropna=False).size().reset_index(name="rows")
    grouped.to_csv(output / "selection-funnel.csv", index=False)
    valid = rows.executed & rows.net_return.notna()
    candidate, curve = ledger_report(rows.loc[valid], np.asarray(ev)[valid], marks, mode="ev", threshold=.05)
    frozen = control.loc[control.executed & control.net_return.notna() & frozen_mask(control, control_spec)].reset_index(drop=True)
    baseline, base_curve = ledger_report(frozen, np.zeros(len(frozen)), control_marks, mode="filter", threshold=0.)
    curve.to_csv(output / "cash-ledger.csv", index=False)
    base_curve.to_csv(output / "control-cash-ledger.csv", index=False)
    report = {"candidate": candidate, "unchanged_frozen_baseline": baseline,
        "eligible": bool(_passes_gate(candidate, baseline, gate_bar="risk")),
        "configuration_trials": 1, "policy": {"family": "gbt", "mode": "ev", "threshold": .05, "dd_brake": None},
        "comparison_uses_same_declared_dates_and_exit_purge": True,
        "historical_execution": "aggregate opens/closes; not ask/bid live fills",
        "research_only": True, "sample": "previously inspected historical revalidation"}
    write(output / "report.json", report)
    return report


def train(scope):
    from nn_meta import config, training_jobs as jobs
    from nn_meta.build_meta_dataset import V4_META_FEATURES
    from nn_meta.feature_contract import require_current_dataset
    from nn_meta.baseline import load_spec
    from nn_meta.temporal_validation import assign_purged_splits, post_freeze_folds, FoldWindow
    from nn_meta.short_dte import design
    if scope["pilot"] or scope["design"] != design() or not config.SHORT_DTE:
        raise ValueError("training requires the complete declared short-DTE campaign")
    base = Path(scope["base"])
    if not read(base / "reports/dte-audit.json").get("passed"):
        raise ValueError("independent entry/roll audit has not passed")
    spec, control_spec = load_spec(), read(scope["parent_spec"])
    ds = jobs.read_dataset(config.META_DATASET_PARQUET)
    require_current_dataset(ds, spec)
    features = V4_META_FEATURES
    if len(features) != 164 or set(ds.symbol.unique()) - set(scope["symbols"]):
        raise ValueError("short-DTE feature/symbol scope changed")
    parent = Path(scope["parent_spec"]).parent
    control = pd.read_parquet(parent / "meta_dataset.parquet", columns=POLICY_COLUMNS)
    marks, control_marks = config.ARTIFACTS / "meta_dataset.marks.parquet", parent / "meta_dataset.marks.parquet"
    # Use the unchanged control's observed calendar for both books' split dates.
    folds = post_freeze_folds(control.entry_ts, frozen_until=control_spec["train_window"][1], n_folds=3, validation_days=40)
    days = pd.DatetimeIndex(control.entry_ts).normalize().unique().sort_values()
    tail = days[int(len(days) * .85)]
    windows = [(f"fold-{i + 1}", window, [0]) for i, window in enumerate(folds)]
    windows.append(("final", FoldWindow(pd.Timestamp(config.WINDOW_START), tail,
        pd.Timestamp(config.WINDOW_END), pd.Timestamp(config.WINDOW_END)), list(range(40))))
    reports = {}
    for label, window, seeds in windows:
        root = config.REPORTS_DIR / "training" / label
        receipt = root / "complete.json"
        if receipt.exists():
            done = read(receipt)
            for path, digest in done["outputs"].items():
                if sha(path) != digest:
                    raise ValueError("completed training/evaluation artifacts changed")
            reports[label] = done["reports"]
            continue
        split = assign_purged_splits(ds, **window.__dict__, embargo="1D")
        control_split = assign_purged_splits(control, **window.__dict__, embargo="1D")
        training = jobs.training_rows(ds, split == "train", features, "label_excess")
        validation = jobs.training_rows(ds, split == "val", features, "label_excess")
        if training.empty or validation.empty:
            raise ValueError("purged train/validation partition is empty")
        prepared = jobs.prepare(training, validation, features, "label_excess")
        del training, validation
        jobs.release_memory()
        destination = config.MODEL_FINAL_DIR / "members" if label == "final" else config.RUNS_DIR / "fold-models" / label
        paths = jobs.run_seeds(prepared, "gbt", seeds, epochs=60, estimators=600, out=destination)
        results = {}
        for partition in (["val"] if label == "final" else ["val", "test"]):
            rows = ds.loc[split == partition].reset_index(drop=True)
            probabilities = jobs.disk_predict("gbt", paths, rows, features)
            ev = jobs.disk_predict("gbt", paths, rows, features, magnitude=True)
            results[partition] = compare(rows, probabilities, ev,
                control.loc[control_split == partition], control_spec,
                marks=marks, control_marks=control_marks, output=root / partition)
        write(root / "training.json", {"window": {k: str(v) for k, v in window.__dict__.items()},
            "bounds": read(prepared / "arrays.json")["bounds"], "seeds": seeds,
            "raw_training_return_tails": {"min": float(ds.loc[split == "train", "net_return"].min()),
                                          "max": float(ds.loc[split == "train", "net_return"].max())},
            "configuration_trials": 1, "feature_count": len(features)})
        outputs = [p for p in root.rglob("*") if p.is_file() and p != receipt]
        outputs += [p for directory in paths for p in directory.iterdir() if p.is_file()]
        write(receipt, {"reports": results, "outputs": {str(p): sha(p) for p in outputs}})
        reports[label] = results
    config.MODEL_FINAL_DIR.mkdir(parents=True, exist_ok=True)
    write(config.MODEL_FINAL_DIR / "experiment.json", {"schema": "v6-short-dte-research-model-v1",
        "expert_identity": scope["campaign"], "design": scope["design"], "feature_names": features,
        "scope_sha256": sha(base / "short_dte_scope.json"), "dataset_sha256": sha(config.META_DATASET_PARQUET),
        "member_receipts": {str(p.relative_to(config.MODEL_FINAL_DIR)): sha(p)
                            for p in sorted((config.MODEL_FINAL_DIR / "members").glob("*/complete.json"))},
        "eligible": reports["final"]["val"]["eligible"], "research_only": True, "deployed": False,
        "historical_revalidation": reports})


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scope", required=True, type=Path)
    train(read(ap.parse_args().scope))
