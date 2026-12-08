# scripts/run_uv2_hour_scan.py — UV2: UV1's rule, 1-hour hold, every entry minute.
"""Implements docs/specs/UV2_HOUR_SCAN_PREREG_20261011.json (frozen 2026-10-11).

  fetch   full-session SIP 1-minute SPY/QQQ bars and full-day 1-minute bars for
          every same-day contract within the session's price range +/- $1
          (reuses UV1's calendar and contract lists). Resumable.
  run     the single scan: 30,240 cells, 200-permutation family-wise null per
          instrument, 2026 confirmation for candidates only. Refuses to overwrite.

Minute index i counts from 09:30 ET (0) to 15:59 (389); entries i = 15..329
(09:45..14:59), exit at i + 60. Matrices are sessions x minutes, numpy throughout.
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

from nn_meta import uv1  # noqa: E402
from nn_meta.uv2 import (  # noqa: E402
    CONF_START,
    DAYS,
    DEV_END,
    ENTRY,
    NPERM,
    OPT_START,
    SEED,
    contracts,
    family,
    fetch_option_day,
    fetch_stock_year,
    hm,
    load_stock_matrix,
    option_returns,
    sessions_all,
    stock_returns,
    summarize,
)

SPEC = REPO / "docs" / "specs" / "UV2_HOUR_SCAN_PREREG_20261011.json"
OUT = REPO / "nn_meta" / "validation" / "uv2-hour-scan-20261011-r0"


def cmd_fetch() -> None:
    load_dotenv(REPO / ".env")
    h = {"APCA-API-KEY-ID": os.environ["ALPACA_PAPER_API_KEY"],
         "APCA-API-SECRET-KEY": os.environ["ALPACA_PAPER_API_SECRET"]}
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda j: fetch_stock_year(h, *j), [(s, y) for s in uv1.TICKERS for y in range(2016, 2027)]))
    print("stock bars done", flush=True)
    sess = [d for d in sessions_all() if d >= OPT_START]
    want: dict[str, list[str]] = {d: [] for d in sess}
    for sym in uv1.TICKERS:
        st = load_stock_matrix(sym, sess)
        by_exp = contracts(sym)
        for k, d in enumerate(sess):
            g = by_exp.get(d)
            lo, hi = np.nanmin(st["l"][k]), np.nanmax(st["h"][k])
            if g is None or not np.isfinite(lo):
                continue
            want[d] += g[(g.strike >= np.floor(lo) - 1) & (g.strike <= np.ceil(hi) + 1)].symbol.tolist()
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda kv: fetch_option_day(h, kv[0], kv[1]), want.items()))
    print(f"option bars done: {len(want)} sessions, {sum(map(len, want.values()))} contract-days", flush=True)


def cmd_run() -> None:
    spec = json.loads(SPEC.read_text())
    if spec.get("status") != "FROZEN":
        raise SystemExit("spec is not frozen")
    if (OUT / "report.json").exists():
        raise SystemExit(f"{OUT}/report.json exists: the scan is single-shot")
    sess = sessions_all()
    dates = pd.to_datetime(pd.Series(sess))
    dow = dates.dt.dayofweek.to_numpy()
    data = {}
    for sym in uv1.TICKERS:
        st = load_stock_matrix(sym, sess)
        m, b, R = stock_returns(st)
        data[sym] = {"m": m, "b": b, "R": R, "st": st}
    opt_idx = np.flatnonzero(np.array(sess) >= OPT_START)
    for sym in uv1.TICKERS:
        st_o = {k: v[opt_idx] for k, v in data[sym]["st"].items()}
        call, put = option_returns(sym, [sess[i] for i in opt_idx], st_o)
        full_c = np.full(data[sym]["m"].shape, np.nan); full_c[opt_idx] = call
        full_p = np.full_like(full_c, np.nan); full_p[opt_idx] = put
        data[sym]["call"], data[sym]["put"] = full_c, full_p
    print("matrices built", flush=True)
    s_arr = np.array(sess)
    windows = {"S": np.flatnonzero(s_arr <= DEV_END),
               "O": np.flatnonzero((s_arr >= OPT_START) & (s_arr <= DEV_END))}
    conf_rows = np.flatnonzero(s_arr >= CONF_START)
    rng = np.random.default_rng(SEED)
    report = {"spec": SPEC.name, "run_at_utc": pd.Timestamp.now(tz="UTC").isoformat(), "families": {}}
    for inst, rows in windows.items():
        dm = {DAYS[k]: dow[rows] == k for k in range(5)}
        dm["All"] = np.ones(len(rows), bool)
        obs = family(inst, data, rows, None, dm)
        obs_max, obs_count = summarize(obs)
        null_max, null_count = [], []
        for _ in range(NPERM):
            pm, pc = summarize(family(inst, data, rows, rng.permutation(len(rows)), dm))
            null_max.append(pm); null_count.append(pc)
        null_max, null_count = np.array(null_max), np.array(null_count)
        thr = float(np.quantile(null_max, 0.95))
        flat = []
        for key, (n, mean, t) in obs.items():
            for j in range(len(ENTRY)):
                if np.isfinite(t[j]):
                    flat.append({"signal": key[0], "direction": key[1], "ticker": key[2], "day": key[3],
                                 "entry_et": hm(int(ENTRY[j])), "n": int(n[j]), "mean": float(mean[j]),
                                 "t": float(t[j]), "fw_p": float((null_max >= t[j]).mean())})
        cells = pd.DataFrame(flat).sort_values("t", ascending=False)
        cand = cells[(cells.t >= 2) & (cells.t > thr)]
        conf = []
        if len(cand):
            cdm = {DAYS[k]: dow[conf_rows] == k for k in range(5)}
            cdm["All"] = np.ones(len(conf_rows), bool)
            cres = family(inst, data, conf_rows, None, cdm)
            for _, c in cand.iterrows():
                n, mean, t = cres[(c.signal, c.direction, c.ticker, c.day)]
                j = hm(list(ENTRY)).index(c.entry_et)
                conf.append(dict(c, conf_n=int(n[j]), conf_mean=float(mean[j]), conf_t=float(t[j]),
                                 conf_pass=bool(mean[j] > 0 and t[j] >= 1)))
        OUT.mkdir(parents=True, exist_ok=True)
        cells.to_parquet(OUT / f"cells_{inst}.parquet")
        report["families"][inst] = {
            "cells": int(len(cells)), "obs_max_t": obs_max, "obs_count_t_ge_2": obs_count,
            "null_max_t_p50_p95": [float(np.median(null_max)), thr],
            "null_count_t_ge_2_mean_p95": [float(null_count.mean()), float(np.quantile(null_count, 0.95))],
            "max_t_fw_p": float((null_max >= obs_max).mean()),
            "count_p": float((null_count >= obs_count).mean()),
            "candidates": int(len(cand)), "confirmation": conf,
            "top20": cells.head(20).to_dict("records")}
        f = report["families"][inst]
        print(f"\n[{'stock' if inst == 'S' else 'options'}] {f['cells']} cells | t>=2: observed {obs_count}, "
              f"chance {f['null_count_t_ge_2_mean_p95'][0]:.0f} (95th {f['null_count_t_ge_2_mean_p95'][1]:.0f}), p {f['count_p']:.3f} | "
              f"max t observed {obs_max:.2f}, chance median {f['null_max_t_p50_p95'][0]:.2f} / 95th {thr:.2f}, p {f['max_t_fw_p']:.3f}")
        print(cells.head(15)[["signal", "direction", "ticker", "day", "entry_et", "n", "mean", "t", "fw_p"]]
              .to_string(index=False, formatters={"mean": lambda x: f"{x*100:+.3f}%"}))
        print("candidates:", len(cand))
        for c in conf:
            print(f"  confirm {c['signal']} {c['direction']} {c['ticker']} {c['day']} {c['entry_et']}: "
                  f"2026 n {c['conf_n']} mean {c['conf_mean']*100:+.3f}% t {c['conf_t']:.2f} -> {'PASS' if c['conf_pass'] else 'FAIL'}")
    (OUT / "report.json").write_text(json.dumps(report, indent=1, default=str) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["fetch", "run"])
    cmd_fetch() if ap.parse_args().cmd == "fetch" else cmd_run()


if __name__ == "__main__":
    main()
