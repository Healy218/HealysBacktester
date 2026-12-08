#!/usr/bin/env python3
"""Queue the user-requested hourly V7-3 update to one verified Codex thread."""
import argparse
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import subprocess
import time
import uuid
from websockets.sync.client import unix_connect

ROOT = Path(__file__).resolve().parents[1]
THREAD = '01a0f318-cc22-7d53-b376-cc14771bf69f'
SOCKET = '/home/healy/.codex/app-server-control/app-server-control.sock'
STATE = ROOT / 'logs/v7-hourly-updates/state.json'
PREFIX = '[Scheduled V7-3 hourly progress]'
PROMPT = '''[Scheduled V7-3 hourly progress]
The user requested this hourly update in this conversation, at :00 America/Chicago.
Check live V7 gate 7-3 progress in /home/healy/Coding/HealysBacktester. Read the
relevant CURRENT_STATE pointers and actual current receipts, including
nn_meta/validation/v7-required-inputs-20260930-r0/{discovery,frontier}/progress.json,
its epochs, v7-frontier-capture-20260930-r0, v7-execution-recovery-20260929-r0,
and v7-mrha-payload-migration-20260929-r1. Verify exact services and recent
journals where accessible; logs/v7-hourly-updates/runtime.json contains the
dispatch-time host service/journal observations, so use it without requesting
fresh host permissions when current enough. Stale receipts alone are not live health. Report a
concise update HERE: current capture/discovery/replay stage and counts, progress
since the previous hourly update, reference admissions, migration/storage,
and any specific failures, stalls or blockers. Distinguish per-pass controller
counters from cumulative retained wave results. Do not repeat a generic
"7-3 remains open" statement. Do not claim closure without all declared evidence.
After September 30 15:45 Central, include whether the separately scheduled V6
catch-up actually resumed, using its journal and latest-run receipt.
This scheduled check is read-only: do not restart, stop, modify, or deploy research
or trading jobs. Preserve the user's ongoing completion work. If 7-3 has been
formally closed against its evidence, give the final completion update and set
stopped=true in logs/v7-hourly-updates/state.json. If the user cancels these
updates, set stopped=true there. Never change permissions or models for a check.
'''


class Rpc:
    def __init__(self):
        self.context = unix_connect(SOCKET, uri='ws://localhost', open_timeout=10)
        self.connection = self.context.__enter__()
        self.number = 0
        self.call('initialize', {'clientInfo': {'name': 'v7-hourly-updates', 'version': '1.0'},
                                'capabilities': {'experimentalApi': True}})
        self.connection.send('{"method":"initialized","params":{}}')

    def call(self, method, params):
        self.number += 1
        number = self.number
        self.connection.send(json.dumps(dict(id=number, method=method, params=params)))
        end = time.monotonic() + 20
        while time.monotonic() < end:
            doc = json.loads(self.connection.recv(timeout=max(0, end-time.monotonic())))
            if doc.get('id') != number:
                continue
            if 'error' in doc:
                raise RuntimeError(method + ': ' + str(doc['error']))
            return doc['result']
        raise TimeoutError(method)

    def close(self):
        self.context.__exit__(None, None, None)


def save(state):
    temp = STATE.with_suffix('.tmp')
    temp.write_text(json.dumps(state, indent=2, sort_keys=True) + '\n')
    temp.replace(STATE)


def capture_runtime():
    units = ['healys-v7-required-discovery-20260930.service', 'healys-v7-required-frontier-20260930.service',
             'healys-v7-discovery-20260930.service', 'healys-v7-frontier-20260930.service',
             'healys-v7-mrha-migration-v2-20260929.service', 'healys-v6-continual.service',
             'healys-v6-continual.timer']
    result = {'observed_at': datetime.now(timezone.utc).isoformat(), 'services': {}}
    for unit in units:
        p = subprocess.run(['systemctl', '--user', 'show', unit, '-p', 'Id', '-p', 'ActiveState',
            '-p', 'SubState', '-p', 'Result', '-p', 'ExecMainStatus', '-p', 'ExecMainStartTimestamp',
            '-p', 'NextElapseUSecRealtime'], capture_output=True, text=True, timeout=10)
        result['services'][unit] = dict(exit_code=p.returncode, output=p.stdout, error=p.stderr)
    p = subprocess.run(['journalctl', '--user', *[arg for unit in units if unit.endswith('.service')
                         for arg in ('-u', unit)], '--since', '-70 minutes', '-n', '40', '--no-pager'],
                       capture_output=True, text=True, timeout=15)
    result['recent_journal'] = dict(exit_code=p.returncode, output=p.stdout, error=p.stderr)
    target = STATE.parent / 'runtime.json'
    temp = target.with_suffix('.tmp')
    temp.write_text(json.dumps(result, indent=2) + '\n')
    temp.replace(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Verify target and queue access; send nothing')
    args = parser.parse_args()
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with STATE.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = json.loads(STATE.read_text())
        if state['thread_id'] != THREAD or state['cwd'] != str(ROOT):
            raise ValueError('Hourly update target differs')
        now = time.time()
        if state.get('stopped') or (not args.check and now < state['next_due_epoch'] and not state.get('pending')):
            return
        rpc = Rpc()
        try:
            thread = rpc.call('thread/read', {'threadId': THREAD, 'includeTurns': False})['thread']
            if thread['id'] != THREAD or thread['cwd'] != str(ROOT):
                raise ValueError('Refusing to send to a different thread/project')
            queued = rpc.call('thread/queue/list', {'threadId': THREAD, 'limit': 100})['data']
            ours = [q for q in queued if any(i.get('text', '').startswith(PREFIX) for i in q['input'])]
            if args.check:
                print(json.dumps(dict(target_verified=True, thread_id=THREAD, status=thread['status'],
                                      pending_updates=len(ours), message_sent=False)))
                return
            if not ours and now >= state['next_due_epoch']:
                capture_runtime()
                due = datetime.fromtimestamp(state['next_due_epoch'], timezone.utc).isoformat()
                key = str(uuid.uuid5(uuid.NAMESPACE_URL, THREAD + '/v7-hourly/' + due))
                q = rpc.call('thread/queue/add', dict(threadId=THREAD, clientUserMessageId=key,
                    input=[dict(type='text', text=PROMPT + '\nScheduled slot (UTC): ' + due)]))['queuedSubmission']
                ours = [q]
                state.update(last_queued_utc=datetime.now(timezone.utc).isoformat(),
                             next_due_epoch=(int(now)//3600+1)*3600, pending=True,
                             sent_count=state.get('sent_count', 0)+1)
                save(state)
            status = rpc.call('thread/read', {'threadId': THREAD, 'includeTurns': False})['thread']['status']['type']
            if ours and status in ('idle', 'notLoaded'):
                if status == 'notLoaded':
                    rpc.call('thread/resume', {'threadId': THREAD})
                # Start only the bound update, never interrupt a user turn or start another queued prompt.
                current = rpc.call('thread/queue/list', {'threadId': THREAD, 'limit': 100})['data']
                ids = {q['id'] for q in current}
                if ours[0]['id'] in ids:
                    rpc.call('thread/queue/start', {'threadId': THREAD, 'queuedSubmissionId': ours[0]['id']})
                state['pending'] = False
            elif not ours:
                state['pending'] = False
            save(state)
            print(json.dumps(dict(thread_id=THREAD, pending=state.get('pending', False),
                                  next_due_epoch=state['next_due_epoch'])))
        finally:
            rpc.close()


if __name__ == '__main__':
    main()
