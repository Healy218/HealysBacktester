"""Send user-requested progress prompts to the existing Herdr session only."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
CAMPAIGN = "v6-short-dte-20260914-now"
THREAD = "01a0a0db-9b61-7012-8d48-cacaad5537e7"
PANE = "w3:p1"
TERMINAL = "term_65b535cab64de4"
HERDR = "/home/healy/.local/bin/herdr"
STATE = ROOT / "logs/v6-progress" / CAMPAIGN / "session-updates.json"


def write_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    tmp.replace(STATE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify target without sending a prompt")
    args = parser.parse_args()
    state = json.loads(STATE.read_text())
    if state.get("stopped") or (not args.check and time.time() < state["next_due_epoch"]):
        return
    result = subprocess.run([HERDR, "pane", "get", PANE], check=True, capture_output=True,
                            text=True, timeout=15)
    pane = json.loads(result.stdout)["result"]["pane"]
    if (pane.get("terminal_id") != TERMINAL or pane.get("agent") != "codex"
            or pane.get("cwd") != str(ROOT)):
        raise ValueError("session update target changed; refusing to send")
    if args.check:
        print(json.dumps({"target_verified": True, "pane": PANE, "thread": THREAD,
                          "agent_status": pane.get("agent_status"), "message_sent": False}))
        return
    # Never type into an approval prompt or interrupt another active user turn.
    # The minute timer retries until this same terminal is idle.
    if pane.get("agent_status") not in ("idle", "done"):
        print("Progress update due; waiting for the current session to become idle.")
        return
    prompt = (
        f"Scheduled half-hour update requested by the user in this session. "
        f"First verify CODEX_THREAD_ID is {THREAD}; if it differs, do not report, "
        f"set stopped=true in {STATE} and stop this recurring update. "
        f"Check {ROOT}/nn_meta/campaigns/{CAMPAIGN}/v6/runs/status.json, "
        f"recent symbol logs and completion receipts, plus "
        f"{ROOT}/logs/v6-progress/{CAMPAIGN}/latest.json. "
        "Reply here concisely with completed symbols out of 449, current stage, "
        "folds/final members only if training has begun, and any failures or pauses. "
        "Distinguish dataset construction from model fitting. Do not restart, change "
        "or deploy anything during this read-only progress check. If the full campaign "
        f"is complete, send its final update and set stopped=true in {STATE}. "
        "If the user cancels these updates, set stopped=true in that same file."
    )
    subprocess.run([HERDR, "agent", "prompt", PANE, prompt], check=True,
                   capture_output=True, text=True, timeout=20)
    state.update(last_sent_utc=datetime.now(timezone.utc).isoformat(),
                 next_due_epoch=time.time() + 1800,
                 sent_count=state.get("sent_count", 0) + 1)
    write_state(state)
    print("Queued the half-hour progress check to the existing session.")


if __name__ == "__main__":
    main()
