# scripts/run_uv1_midday_fade.py — UV1: fade the morning move at 10:30 Central.
"""Implements docs/specs/UV1_MIDDAY_FADE_PREREG_20261011.json (frozen 2026-10-11).

  fetch   Alpaca calendar, SIP 1-minute SPY/QQQ bars (09:30-13:59 ET kept),
          same-day option contracts and the selected contracts' 1-minute bars
          (11:30-13:36 ET). Resumable; raw files under nn_meta/data_cache_uv1/.
  run     The single pre-registered evaluation. Refuses to overwrite its output.

Decision 11:30 ET from the 11:29 bar close; entry 11:30 bar VWAP; exit 13:30
bar VWAP. Filter |m| >= 1% (m = 11:29 close / 09:30 open - 1) skips. Signal A
bets against m; signal B against the 15-minute bar 11:15 open -> 11:29 close.
Options: first strike OTM on the bet's side, same-day expiry, buy mid x 1.05,
sell mid x 0.95, $0.05/contract/side fees (mid = fill-minute trade VWAP).
Stock: 1 bp per side (stress 2 bp). Read-only data keys: ALPACA_PAPER_* (the
retired V6 account, as the OI recorder), so the V8 H1 paper budget is untouched.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from nn_meta.uv1 import (  # noqa: E402
    CACHE,
    CONF_START,
    DAYS,
    DEV_END,
    END,
    OPT_FROM,
    TICKERS,
    build_trades,
    describe,
    fetch_calendar,
    fetch_contracts_month,
    fetch_option_day,
    fetch_stock_year,
    half,
    select_contracts,
    tstat,
)

SPEC = REPO / "docs" / "specs" / "UV1_MIDDAY_FADE_PREREG_20261011.json"
OUT = REPO / "nn_meta" / "validation" / "uv1-midday-fade-20261011-r0"


def cmd_fetch() -> None:
    load_dotenv(REPO / ".env")
    h = {"APCA-API-KEY-ID": os.environ["ALPACA_PAPER_API_KEY"],
         "APCA-API-SECRET-KEY": os.environ["ALPACA_PAPER_API_SECRET"]}
    CACHE.mkdir(parents=True, exist_ok=True)
    cal = fetch_calendar(h)
    jobs = [(s, y) for s in TICKERS for y in range(2016, 2027)]
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda j: fetch_stock_year(h, *j), jobs))
    print("stock bars done", flush=True)
    months = pd.period_range(OPT_FROM[:7], END[:7], freq="M").strftime("%Y-%m")
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda j: fetch_contracts_month(h, *j), [(s, m) for s in TICKERS for m in months]))
    print("contracts done", flush=True)
    sessions = cal[(cal.date >= OPT_FROM) & (cal.date <= END) & (cal.close == "16:00")].date.tolist()
    sel = select_contracts(sessions)
    sel.to_parquet(CACHE / "selection.parquet")
    per_day = sel.melt(id_vars="date", value_vars=["call", "put"]).dropna().groupby("date")["value"].apply(list)
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda kv: fetch_option_day(h, kv[0], kv[1]), per_day.items()))
    print(f"option bars done: {len(per_day)} sessions", flush=True)


def cmd_run() -> None:
    spec = json.loads(SPEC.read_text())
    if spec.get("status") != "FROZEN":
        raise SystemExit("spec is not frozen")
    if (OUT / "report.json").exists():
        raise SystemExit(f"{OUT}/report.json exists: the dev run is single-shot")
    cal = pd.read_parquet(CACHE / "calendar.parquet")
    trades, skips = build_trades(cal)
    trades["fold"] = half(trades.date)
    dev = trades[trades.date <= DEV_END]
    conf = trades[trades.date >= CONF_START]
    folds_all = {"S": [f"{y}H{k}" for y in range(2016, 2026) for k in (1, 2)],
                 "O": [f"{y}H{k}" for y in (2024, 2025) for k in (1, 2)]}
    need = {"S": 14, "O": 3}
    res = {}
    for inst in ("O", "S"):
        for sig in ("A", "B"):
            for sym in TICKERS:
                for day in DAYS + ("All",):
                    name = f"{inst}_{sig}_{sym}_{day}"
                    sel = (dev.instrument == inst) & (dev.signal == sig) & (dev.ticker == sym)
                    if day != "All":
                        sel &= dev.dow == day
                    g = dev[sel]
                    v = describe(g)
                    fm = g.groupby("fold").ret.mean()
                    v["folds_positive"] = int(sum(fm.get(f, -1) > 0 for f in folds_all[inst]))
                    v["folds_total"] = len(folds_all[inst])
                    v["fold_means"] = {f: (float(fm[f]) if f in fm else None) for f in folds_all[inst]}
                    if inst == "S":
                        ms, ts, _ = tstat(g.ret_stress.to_numpy())
                        v["stress"] = {"mean": ms, "t": ts}
                    res[name] = v
    names = list(res)
    p = np.array([res[k]["p_one_sided"] if res[k]["p_one_sided"] == res[k]["p_one_sided"] else 1.0 for k in names])
    order = np.argsort(p)
    m = len(p)
    adj = np.empty(m)
    run = 0.0
    for i, j in enumerate(order):
        run = max(run, min(1.0, (m - i) * p[j]))
        adj[j] = run
    passes = []
    for k, a in zip(names, adj):
        v = res[k]
        inst = k[0]
        g = {"edge": bool(v["mean"] is not None and v["mean"] > 0 and (v["t"] or 0) >= 2),
             "multiple_testing": bool(a < 0.05),
             "folds": bool(v["folds_positive"] >= need[inst]),
             "cost_stress": bool(inst == "O" or (v["stress"]["mean"] > 0 and (v["stress"]["t"] or 0) >= 2))}
        v["holm_p"] = float(a)
        v["gates"] = g
        v["pass"] = all(g.values())
        if v["pass"]:
            passes.append(k)
    confirmation = {}
    for k in passes:
        inst, sig, sym, day = k.split("_")
        sel = (conf.instrument == inst) & (conf.signal == sig) & (conf.ticker == sym)
        if day != "All":
            sel &= conf.dow == day
        c = describe(conf[sel])
        c["pass"] = bool(c["mean"] is not None and c["mean"] > 0 and (c["t"] or 0) >= 1)
        confirmation[k] = c
    OUT.mkdir(parents=True, exist_ok=True)
    trades.to_parquet(OUT / "trades.parquet")
    report = {"spec": SPEC.name, "run_at_utc": pd.Timestamp.now(tz="UTC").isoformat(),
              "skips": skips, "variants": res, "dev_passes": passes, "confirmation": confirmation}
    (OUT / "report.json").write_text(json.dumps(report, indent=1, default=str) + "\n")
    print(f"{'variant':16} {'n':>5} {'mean':>8} {'t':>6} {'holm':>6} {'folds':>6} {'hit':>5}  pass")
    for k in names:
        v = res[k]
        print(f"{k:16} {v['n']:5d} {v['mean']*100:7.3f}% {v['t']:6.2f} {v['holm_p']:6.3f} "
              f"{v['folds_positive']:2d}/{v['folds_total']:<3d} {v['hit_rate']*100:4.0f}%  {'PASS' if v['pass'] else '-'}")
    print("skips:", json.dumps(skips))
    print("dev passes:", passes or "none")
    for k, c in confirmation.items():
        print(f"confirm {k}: n {c['n']} mean {c['mean']*100:.3f}% t {c['t']:.2f} -> {'PASS' if c['pass'] else 'FAIL'}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["fetch", "run"])
    a = ap.parse_args()
    cmd_fetch() if a.cmd == "fetch" else cmd_run()


if __name__ == "__main__":
    main()
