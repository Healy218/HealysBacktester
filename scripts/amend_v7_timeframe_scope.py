"""Amend the active V7 plan to the user-approved 5/15/30 signal scope."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nn_meta.multitimeframe_catalog import canonical, registered_catalog


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--active', type=Path, action='append', required=True)
    args = parser.parse_args()

    plan_path = args.plan
    envelope = json.loads(plan_path.read_text())
    plan = envelope['plan']
    symbols = plan['catalog']['symbols']
    plan['catalog'] = registered_catalog(symbols)
    plan['timeframe_scope_amendment'] = {
        'signal_minutes': [5, 15, 30],
        'dropped_signal_minutes': [1],
        'execution_cadence_minutes': 1,
        'reason': 'User-directed campaign reduction for build time and storage footprint',
    }
    unsigned = {key: value for key, value in plan.items() if key != 'plan_sha256'}
    plan['plan_sha256'] = hashlib.sha256(canonical(unsigned).encode()).hexdigest()
    envelope['plan'] = plan
    plan_path.write_text(json.dumps(envelope, sort_keys=True, indent=2) + '\n')
    plan_file_sha = digest(plan_path)

    for active_path in args.active:
        active = json.loads(active_path.read_text())
        active['plan_file_sha256'] = plan_file_sha
        active['plan_sha256'] = plan['plan_sha256']
        active['timeframe_scope'] = '5/15/30-minute signals; one-minute observed option execution'
        active_path.write_text(json.dumps(active, sort_keys=True, indent=2) + '\n')

    print(json.dumps({
        'signal_minutes': plan['catalog']['signal_minutes'],
        'variants_per_symbol': plan['catalog']['variants_per_symbol'],
        'columns': 221,
        'plan_sha256': plan['plan_sha256'],
        'plan_file_sha256': plan_file_sha,
    }, indent=2))


if __name__ == '__main__':
    main()
