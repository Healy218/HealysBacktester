"""Explicit research contract and independent entry/roll audit for short V6.

This module never changes deployed policy, copies labels, or authorizes alerts.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import json
import math

from nn_meta.decision_contracts import SHORT_DTE_POLICY
from options.data.provider import parse_occ_symbol

EXPERIMENT = "v6-actual-1-9-v1"


def design():
    return {
        "schema": EXPERIMENT, "selection_policy": SHORT_DTE_POLICY,
        "actual_calendar_dte": [1, 9], "exclude_zero_dte": True,
        "target_grid": [1, 5], "weekly_additions": [2, 4, 7],
        "weekly_membership": "unchanged frozen baseline list",
        "tie_break": ["nearest expiry", "earlier expiry", "nearest raw ATM strike", "lower strike", "OCC"],
        "no_entry_contract": "unfilled; retain proposal and rejection",
        "no_roll_contract": "terminate after prior sale; retain proceeds in cash",
        "roll_limit": 60, "fill_dte_guard": "also require 1–9 DTE at actual purchase",
        "historical_execution": "causal aggregate opens/closes with original roll triggers",
        "forward_expiry_cutoff": "not applied to this historical DTE-only trial",
        "cost_per_side": .0015, "contract_multiplier": 100,
        "sizing": "EV-weighted fractional; five slots, one symbol, 10% cap",
        "model": "40 GBT classifier/Huber magnitude pairs; 600 trees maximum",
        "label": "label_excess", "magnitude_winsor": "train-only 1st/99th percentiles",
        "raw_return_cap": None, "dte_feature_denominator": 45,
        "policy": {"mode": "ev", "threshold": .05, "dd_brake": None},
        "configuration_trials": 1,
        "family_and_threshold_search": "disabled; retain deployed GBT/EV policy",
        "historical_window": ["2024-08-26", "2026-08-24"],
        "evaluation": "three post-freeze purged folds; 40 validation sessions; one-day embargo",
        "final_validation": "last 15% of observed dates, purged; revalidation only",
        "comparison": "unchanged broad-DTE frozen baseline on identical declared split dates",
        "historical_claim": "previously inspected revalidation, not untouched holdout",
        "future_evaluation": "must be declared separately before future outcomes are inspected",
        "research_only": True, "deployment": False,
    }


def proposal_spec(parent, *, inputs_sha256, config_hash, feature_contract, execution):
    """Reuse proposal parameters, with original DTE winners kept only as control metadata."""
    result = deepcopy(parent)
    result.update(feature_contract_version=feature_contract, execution=execution,
                  dte_grid=[1, 5], config_hash=config_hash,
                  short_dte_experiment=design(), v6_inputs_sha256=inputs_sha256)
    for symbol in result["symbols"].values():
        for entry in symbol["strategies"].values():
            entry["control_dte"] = entry.pop("dte")
            entry.pop("train_option", None)
    return result


def audit_attempts(attempts, *, net_return=None, gross_return=None, expected_fills=None):
    """Reconcile OCC dates and cash-per-contract independently of label compounding."""
    import pandas as pd
    fills = []
    previous_exit = None
    for number, attempt in enumerate(attempts):
        if attempt["selection_policy"] != SHORT_DTE_POLICY:
            raise ValueError("entry/roll lacks the strict short-DTE policy")
        stamp = pd.Timestamp(attempt["decision_ts"])
        if stamp.date() != date.fromisoformat(attempt["decision_date"]):
            raise ValueError("decision date differs from timestamp")
        contract = attempt.get("contract")
        if contract is not None:
            actual = (parse_occ_symbol(contract)[1] - stamp.date()).days
            if not 1 <= actual <= 9 or actual != attempt["actual_dte"]:
                raise ValueError("entry/roll violates actual 1–9 DTE")
        if attempt["status"] != "filled":
            if number != len(attempts) - 1:
                raise ValueError("execution resumed after a rejected leg")
            continue
        if contract is None:
            raise ValueError("filled leg lacks a contract")
        start, end = pd.Timestamp(attempt["entry"]), pd.Timestamp(attempt["exit"])
        if start < stamp or end <= start or previous_exit is not None and start < previous_exit:
            raise ValueError("noncausal or overlapping fill legs")
        if not 1 <= (parse_occ_symbol(contract)[1] - start.date()).days <= 9:
            raise ValueError("actual purchase is outside 1–9 DTE")
        prices = [float(attempt[k]) for k in ("entry_open", "exit_close")]
        if not all(math.isfinite(v) and v > 0 for v in prices):
            raise ValueError("invalid aggregate fill price")
        fills.append(prices)
        previous_exit = end
    if expected_fills is not None and len(fills) != expected_fills:
        raise ValueError("fill count differs from independently audited legs")
    if not fills:
        if net_return is not None and not pd.isna(net_return):
            raise ValueError("unfilled proposal has a return")
        return {"fills": 0, "net_return": None}
    # One dollar reinvested, explicit fractional contract units and 100x multiplier.
    cash, gross_cash = 1., 1.
    for buy, sell in fills:
        units = cash / (buy * 100 * 1.0015)
        cash = units * sell * 100 * .9985
        gross_cash = gross_cash / (buy * 100) * sell * 100
    for observed, calculated in ((net_return, cash - 1), (gross_return, gross_cash - 1)):
        if observed is not None and not math.isclose(float(observed), calculated, rel_tol=1e-10, abs_tol=1e-12):
            raise ValueError("independent per-leg cash/fill reconciliation failed")
    return {"fills": len(fills), "net_return": cash - 1, "gross_return": gross_cash - 1}


def audit_rows(rows):
    """No row, unfilled proposal or replacement leg can bypass the audit."""
    from collections import Counter
    counts = Counter()
    for row in rows.to_dict("records"):
        attempts = json.loads(row["selection_audit_json"])
        if not attempts:
            raise ValueError("proposal has no selection evidence")
        result = audit_attempts(attempts, net_return=row["net_return"],
                               gross_return=row["gross_return"], expected_fills=int(row["n_fills"]))
        if bool(result["fills"]) != bool(row["executed"]):
            raise ValueError("executed flag differs from actual legs")
        for a in attempts:
            counts[(int(row["dte"]), a.get("actual_dte"), a["status"], a["roll_index"] > 0)] += 1
    return [{"target_dte": k[0], "actual_dte": k[1], "status": k[2],
             "roll": k[3], "count": n} for k, n in sorted(counts.items(), key=lambda item: str(item[0]))]
