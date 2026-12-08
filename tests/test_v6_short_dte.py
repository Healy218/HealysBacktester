from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from nn_meta.decision_contracts import DecisionContractSelector, SHORT_DTE_POLICY
from nn_meta.short_dte import audit_attempts, audit_rows, design, proposal_spec
from options.data.provider import OptionContract
from options.execution import Execution, execute_trade_returns


def contract(expiration, strike=100., root="SPY", underlying="SPY"):
    return OptionContract(f'{root}{expiration:%y%m%d}C{int(strike * 1000):08d}',
                          underlying, expiration, strike, "C")


class Chain:
    point_in_time_chain = True

    def __init__(self, contracts, bars=None):
        self.contracts, self.bars, self.calls = contracts, bars or {}, []

    def get_chain(self, symbol, **kwargs):
        self.calls.append(kwargs)
        return [c for c in self.contracts if kwargs["expiration_gte"] <= c.expiration <= kwargs["expiration_lte"]]

    def get_contract_bars(self, occ, start, end, interval):
        return self.bars.get(occ, pd.DataFrame()).copy()


@pytest.mark.parametrize("days,selected", [(0, False), (1, True), (9, True), (10, False)])
def test_actual_occ_boundaries(days, selected):
    start = date(2025, 1, 2)
    provider = Chain([contract(start + timedelta(days=days))])
    selector = DecisionContractSelector(provider, policy=SHORT_DTE_POLICY)
    result = selector.select("SPY", as_of=start, raw_spot=100, target_dte=5, right="C")
    assert (result is not None) == selected
    assert provider.calls[0]["as_of"] == date(2025, 1, 1)
    assert provider.calls[0]["expiration_gte"] == date(2025, 1, 3)
    assert provider.calls[0]["expiration_lte"] == date(2025, 1, 11)


def test_selects_eligible_alternative_instead_of_filtering_old_winner():
    start = date(2025, 1, 2)
    provider = Chain([contract(start + timedelta(days=1)), contract(start + timedelta(days=10))])
    old = DecisionContractSelector(provider).select("SPY", as_of=start, raw_spot=100, target_dte=7, right="C")
    new = DecisionContractSelector(provider, policy=SHORT_DTE_POLICY).select("SPY", as_of=start, raw_spot=100, target_dte=7, right="C")
    assert (old.expiration - start).days == 10
    assert (new.expiration - start).days == 1


@pytest.mark.parametrize("decision,expiration,actual", [
    (date(2025, 1, 17), date(2025, 1, 21), 4),  # MLK weekend: calendar, not sessions.
    (date(2025, 7, 3), date(2025, 7, 5), 2),   # Holiday plus Saturday OCC expiry.
    (date(2025, 12, 31), date(2026, 1, 9), 9),
])
def test_weekend_holiday_and_year_boundary(decision, expiration, actual):
    selector = DecisionContractSelector(Chain([contract(expiration)]), policy=SHORT_DTE_POLICY)
    assert selector.select("SPY", as_of=decision, raw_spot=100, target_dte=5, right="C")
    assert selector.last_selection["actual_dte"] == actual


def test_ties_aliases_and_missing_contracts():
    start = date(2025, 1, 2)
    contracts = [contract(start + timedelta(days=d), s) for d in (4, 6) for s in (99., 101.)]
    for values in (contracts, list(reversed(contracts))):
        selected = DecisionContractSelector(Chain(values), policy=SHORT_DTE_POLICY).select(
            "SPY", as_of=start, raw_spot=100, target_dte=5, right="C")
        assert selected.expiration == date(2025, 1, 6) and selected.strike == 99
    provider = Chain([contract(date(2025, 1, 3), root="OLD")])
    with pytest.raises(ValueError, match="alias evidence"):
        DecisionContractSelector(provider, policy=SHORT_DTE_POLICY).select(
            "SPY", as_of=start, raw_spot=100, target_dte=1, right="C")
    provider.historical_chain_member = lambda symbol, occ, as_of: as_of == date(2025, 1, 1)
    selector = DecisionContractSelector(provider, policy=SHORT_DTE_POLICY)
    assert selector.select("SPY", as_of=start, raw_spot=100, target_dte=1, right="C").symbol.startswith("OLD")
    request = DecisionContractSelector(Chain([]), policy=SHORT_DTE_POLICY).request(
        "SPY", signal_bar_open="2025-01-02T14:30Z", raw_spot=100, target_dte=1, right="C")
    assert request["status"] == "unselected" and request["contract"] is None


def prices(times, opens=2., closes=3.):
    return pd.DataFrame({"Open": opens, "High": 4., "Low": 1., "Close": closes, "Volume": 100},
                        index=pd.DatetimeIndex(times))


def run_trade(contracts, bars):
    index = pd.DatetimeIndex(["2025-01-02 14:30", "2025-01-02 14:45", "2025-01-02 15:00",
        "2025-01-03 14:30", "2025-01-03 14:45", "2025-01-03 15:00",
        "2025-01-06 14:30", "2025-01-06 14:45", "2025-01-06 15:00"])
    raw = pd.Series(100., index=index)
    raw.attrs["price_basis"] = "raw"
    execution = Execution("SPY", "15m", "2025-01-07", Chain(contracts, bars),
                          {"DECISION_CHAIN_POLICY": SHORT_DTE_POLICY})
    return execute_trade_returns(execution, [(index[0], index[-1], 0)], raw, index, 1, collect_marks=True)


def test_every_roll_checked_and_missing_replacement_retains_prior_sale():
    first, forbidden = contract(date(2025, 1, 3)), contract(date(2025, 1, 20))
    bars = {first.symbol: prices(["2025-01-02 14:45", "2025-01-02 15:00", "2025-01-03 14:30", "2025-01-03 14:45"])}
    records, meta = run_trade([first, forbidden], bars)
    record = records[0]
    attempts = record["selection_audit"]
    assert len(attempts) == 2 and attempts[-1]["status"] == "no_contract"
    assert attempts[-1]["roll_index"] == 1 and record["n_fills"] == 1
    checked = audit_attempts(attempts, net_return=record["net_return"], gross_return=record["gross_return"], expected_fills=1)
    assert checked["net_return"] == pytest.approx(3 * .9985 / (2 * 1.0015) - 1)
    assert len(meta["blotter"][0]) == 1


def test_replacement_contract_is_selected_within_nine_days():
    first, second = contract(date(2025, 1, 3)), contract(date(2025, 1, 7))
    bars = {first.symbol: prices(["2025-01-02 14:45", "2025-01-02 15:00", "2025-01-03 14:30", "2025-01-03 14:45"]),
            second.symbol: prices(["2025-01-06 14:30", "2025-01-06 14:45", "2025-01-06 15:00"])}
    record = run_trade([first, second], bars)[0][0]
    assert record["n_fills"] == 2
    audit_attempts(record["selection_audit"], net_return=record["net_return"], expected_fills=2)


def test_fill_delayed_into_zero_dte_is_rejected():
    c = contract(date(2025, 1, 3))
    record = run_trade([c], {c.symbol: prices(["2025-01-03 14:30", "2025-01-03 14:45"])})[0][0]
    assert not record["executed"]
    assert record["selection_audit"][0]["status"] == "fill_outside_actual_dte"


def test_independent_audit_detects_mutated_roll_expiry_and_cash():
    c = contract(date(2025, 1, 3))
    record = run_trade([c], {c.symbol: prices(["2025-01-02 14:45", "2025-01-02 15:00"])})[0][0]
    with pytest.raises(ValueError, match="cash/fill"):
        audit_attempts(record["selection_audit"], net_return=100.)
    attempts = deepcopy(record["selection_audit"])
    attempts[0]["contract"] = contract(date(2025, 1, 20)).symbol
    with pytest.raises(ValueError, match="1–9"):
        audit_attempts(attempts)


def test_baseline_parameters_preserved_without_claiming_old_dte_winner():
    parent = {"symbols": {"SPY": {"strategies": {"ma": {"params": {"fast": 2}, "dte": 30, "train_option": {"30": 1}}}}}}
    before = deepcopy(parent)
    result = proposal_spec(parent, inputs_sha256="a" * 64, config_hash="new", feature_contract="new", execution={})
    assert parent == before
    entry = result["symbols"]["SPY"]["strategies"]["ma"]
    assert entry["params"] == {"fast": 2} and entry["control_dte"] == 30
    assert "dte" not in entry and "train_option" not in entry
    assert design()["raw_return_cap"] is None


@pytest.mark.parametrize("hour,minute,allowed", [(22, 29, False), (22, 30, True), (8, 29, True), (8, 30, False), (15, 0, False)])
def test_training_schedule_avoids_live_and_refresh(hour, minute, allowed):
    from scripts.v6_short_dte_campaign import check_nightly_window
    now = datetime(2026, 9, 14, hour, minute, tzinfo=timezone.utc)
    if allowed:
        assert 0 < check_nightly_window(now) <= 36000
    else:
        with pytest.raises(ValueError, match="22:30"):
            check_nightly_window(now)


def test_immediate_start_keeps_morning_cutoff_and_does_not_open_future_days():
    from scripts.v6_short_dte_campaign import check_nightly_window, unit_files
    start = "2026-09-14T18:30:00+00:00"
    now = datetime(2026, 9, 14, 18, 30, tzinfo=timezone.utc)
    assert check_nightly_window(now, initial_start_utc=start) == 14 * 3600
    for blocked in [now - timedelta(minutes=1), now + timedelta(days=1),
                    datetime(2026, 9, 15, 8, 30, tzinfo=timezone.utc)]:
        with pytest.raises(ValueError, match="22:30"):
            check_nightly_window(blocked, initial_start_utc=start)
    assert check_nightly_window(datetime(2026, 9, 15, 8, 29, tzinfo=timezone.utc),
                                initial_start_utc=start) == 60
    with pytest.raises(ValueError, match="UTC"):
        check_nightly_window(now, initial_start_utc="2026-09-14T18:30:00")
    units = unit_files({"campaign": "early", "base": "/tmp/early", "research_root": "/tmp",
                        "resources": {"initial_start_utc": start}})
    assert "RuntimeMaxSec=24h" in units["healys-early.service"]
    assert "MemoryMax=8G" in units["healys-early.service"]
    assert "CPUQuota=200%" in units["healys-early.service"]


def test_default_policy_unchanged_and_short_config_explicit(tmp_path):
    code = "from nn_meta import config as c; from nn_meta.feature_contract import CONTRACT_VERSION; import json; print(json.dumps([c.DTE_GRID,c.EXEC_CONFIG,c.DTE_FEATURE_DENOMINATOR,CONTRACT_VERSION]))"
    env = {k:v for k,v in os.environ.items() if not k.startswith("NN_META_")}
    default = subprocess.run([sys.executable, "-c", code], env=env, text=True, capture_output=True, check=True)
    assert json.loads(default.stdout.splitlines()[-1])[0] == [1, 5, 10, 30, 45]
    env.update(NN_META_POOL="v6", NN_META_CAMPAIGN="test-short", NN_META_SHORT_DTE="1",
        NN_META_V6_EXPANDED="1", NN_META_V6_INPUTS=str(tmp_path / "inputs.json"), NN_META_V6_INPUTS_SHA256="a" * 64)
    short = subprocess.run([sys.executable, "-c", code], env=env, text=True, capture_output=True, check=True)
    grid, execution, denominator, contract_version = json.loads(short.stdout.splitlines()[-1])
    assert grid == [1, 5] and execution["DECISION_CHAIN_POLICY"] == SHORT_DTE_POLICY
    assert denominator == 45 and contract_version.endswith("actual-1-9-v1")


def test_source_snapshot_excludes_existing_models_and_raw_data(tmp_path):
    from scripts.v6_short_dte_campaign import source_files
    for relative in ("nn_meta/decision_contracts.py", "nn_meta/artifacts_v6/accidental.py",
                     "nn_meta/campaigns/old/source/script.py", "scripts/train.py", "scripts/.env"):
        p = tmp_path / relative
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("placeholder")
    assert {str(p.relative_to(tmp_path)) for p in source_files(tmp_path)} == {"nn_meta/decision_contracts.py", "scripts/train.py"}


def policy_rows():
    rows = pd.DataFrame({"symbol": ["SPY", "SPY", "QQQ", "IWM", "GLD", "SLV", "DIA", "AA", "BB"],
        "strategy": "ma", "trade_idx": 0, "dte": [1, 5, 1, 1, 1, 1, 1, 1, 1],
        "entry_ts": pd.Timestamp("2025-01-02 14:30"), "exit_ts": pd.Timestamp("2025-01-02 15:30"),
        "expiration": "2025-01-03", "executed": True, "net_return": .1})
    rows.loc[8, "executed"] = False
    rows.loc[8, "net_return"] = np.nan
    return rows


def test_selection_funnel_retains_variants_slot_rejections_and_unfilled_rows():
    from scripts.train_v6_short_dte import selection_funnel
    rows = policy_rows()
    ev = np.array([.2, .3, .4, .5, .6, .7, .8, .01, .9])
    funnel, selected = selection_funnel(rows, np.full(len(rows), .6), ev)
    assert len(funnel) == len(rows) and len(selected) == 5
    assert funnel.stage.value_counts().to_dict() == {"allocated": 5, "lost_dte_comparison": 1,
        "allocation_rejected": 1, "below_ev_threshold": 1, "unfilled": 1}
    assert selected.size_fraction.max() <= .1
    assert not selected.symbol.duplicated().any()
    assert funnel.loc[0, "stage"] == "lost_dte_comparison"
    assert (funnel.actual_dte == 1).all()


def test_ledger_comparison_reconciles_cash_and_refuses_automatic_empty_baseline_pass(tmp_path):
    from scripts.train_v6_short_dte import compare
    from nn_meta.mark_stream import stable_trade_id
    rows = policy_rows().iloc[[0]].reset_index(drop=True)
    rows["fill_entry_ts"] = pd.Timestamp("2025-01-02 14:45")
    rows["fill_exit_ts"] = pd.Timestamp("2025-01-02 15:45")
    rows["gross_return"] = .1
    rows["net_return"] = 1.1 * .9985 / 1.0015 - 1
    rows["n_fills"] = 1
    rows["n_rolls"] = 0
    identifier = stable_trade_id(rows).iloc[0]
    marks = pd.DataFrame({"trade_id": [identifier] * 2,
        "mark_ts": [rows.fill_entry_ts.iloc[0], rows.fill_exit_ts.iloc[0]],
        "gross_return": [0., .1], "cost_entries": [1, 1], "cost_exits": [0, 1]})
    path = tmp_path / "marks.parquet"
    marks.to_parquet(path, index=False)
    result = compare(rows, np.array([.6]), np.array([.2]), rows,
        {"symbols": {"SPY": {"strategies": {"ma": {"dte": 1}}}}},
        marks=path, control_marks=path, output=tmp_path / "comparison")
    assert result["candidate"]["independent_ledger_match"]
    assert result["unchanged_frozen_baseline"]["independent_ledger_match"]
    assert not result["eligible"]  # One selected trade cannot clear the ten-trade gate.


def test_generated_units_are_separate_bounded_and_do_not_notify(tmp_path):
    from scripts.v6_short_dte_campaign import unit_files
    scope = {"campaign": "short-test", "base": str(tmp_path / "v6"), "research_root": str(tmp_path)}
    units = unit_files(scope)
    assert len(units) == 4
    service = units["healys-short-test.service"]
    assert "MemoryMax=8G" in service and "CPUQuota=200%" in service and "RuntimeMaxSec=10h" in service
    assert "22:30:00 UTC" in units["healys-short-test.timer"]
    assert "Persistent=false" in units["healys-short-test.timer"]
    assert "--telegram" not in units["healys-short-test-progress.service"]
    assert '"--campaign" "short-test"' in service


def test_short_watcher_uses_exact_campaign_and_exposes_nightly_pause(tmp_path):
    from scripts.watch_v6_progress import snapshot, render
    base = tmp_path / "nn_meta/campaigns/new/v6"
    (base / "runs").mkdir(parents=True)
    (base / "short_dte_scope.json").write_text(json.dumps({"campaign": "new", "symbols": ["SPY"],
        "pilot": False, "resources": {"schedule_utc": "22:30–08:30", "memory_max_gib": 8}}))
    (base / "runs/status.json").write_text(json.dumps({"campaign": "new", "status": "running", "stage": "build"}))
    s = snapshot(tmp_path, "new", [])
    assert s["counts"]["final_seed_jobs"] == 0
    assert "paused/stopped" in render(s, None)
    (base / "runs/status.json").write_text(json.dumps({"campaign": "old", "status": "complete"}))
    with pytest.raises(ValueError, match="campaign mismatch"):
        snapshot(tmp_path, "new", [])


def test_real_gbt_heads_use_164_features_train_only_bounds_and_verified_resume(tmp_path, monkeypatch):
    from nn_meta import training_jobs as jobs
    random = np.random.default_rng(17)
    features = [f"f{i}" for i in range(164)]
    train = pd.DataFrame(random.normal(size=(500, 164)), columns=features)
    val = pd.DataFrame(random.normal(size=(240, 164)), columns=features)
    train["label_excess"] = (train.f0 > 0).astype(int)
    train["net_return"] = np.linspace(-.9, 5., len(train))
    val["label_excess"] = (val.f0 > 0).astype(int)
    val["net_return"] = 1000.  # Validation tails must not determine training bounds.
    original_returns = train.net_return.copy()
    prepared = jobs.prepare(train, val, features, "label_excess", root=tmp_path / "prepared")
    doc = json.loads((prepared / "arrays.json").read_text())
    assert doc["bounds"] == pytest.approx(np.quantile(original_returns, [.01, .99]))
    assert train.net_return.equals(original_returns)
    monkeypatch.setenv("NN_META_TRAIN_THREADS", "1")
    out = tmp_path / "member"
    out.mkdir()
    jobs.worker(prepared, out, "gbt", 0, 60, 20)
    assert jobs.reusable(out, jobs.settings(prepared, "gbt", 0, 60, 20))
    assert np.isfinite(jobs.disk_predict("gbt", [out], val, features)).all()
    assert np.isfinite(jobs.disk_predict("gbt", [out], val, features, magnitude=True)).all()
    (out / "params.json").write_text("{}")
    with pytest.raises(ValueError):
        jobs.reusable(out, jobs.settings(prepared, "gbt", 0, 60, 20))
