import json
import sys

from scripts import v7_hourly_updates as updates


def test_hourly_queue_is_once_and_waits_for_busy_chat(tmp_path, monkeypatch):
    state_path = tmp_path / 'state.json'
    monkeypatch.setattr(updates, 'STATE', state_path)
    monkeypatch.setattr(sys, 'argv', ['hourly-updates'])
    monkeypatch.setattr(updates.time, 'time', lambda: 7200.0)
    monkeypatch.setattr(updates, 'capture_runtime', lambda: None)
    state_path.write_text(json.dumps(dict(thread_id=updates.THREAD, cwd=str(updates.ROOT),
                                         next_due_epoch=7200, stopped=False, pending=False)))
    calls, queue = [], []
    runtime = {'type': 'active'}

    class FakeRpc:
        def call(self, method, params):
            calls.append(method)
            if method == 'thread/read':
                return {'thread': {'id': updates.THREAD, 'cwd': str(updates.ROOT), 'status': runtime}}
            if method == 'thread/queue/list':
                return {'data': queue.copy()}
            if method == 'thread/queue/add':
                q = {'id': 'update', 'input': params['input']}
                queue.append(q)
                return {'queuedSubmission': q}
            if method == 'thread/queue/start':
                assert params['queuedSubmissionId'] == 'update'
                queue.clear()
                return {'turn': {'id': 'hourly'}}
            raise AssertionError(method)

        def close(self):
            pass

    monkeypatch.setattr(updates, 'Rpc', FakeRpc)
    updates.main()
    updates.main()
    assert calls.count('thread/queue/add') == 1
    assert 'thread/queue/start' not in calls
    runtime['type'] = 'idle'
    updates.main()
    assert calls.count('thread/queue/start') == 1
    assert json.loads(state_path.read_text())['next_due_epoch'] == 10800
    assert not json.loads(state_path.read_text())['pending']
    before = len(calls)
    updates.main()
    assert len(calls) == before


def test_cancelled_schedule_never_connects(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, 'STATE', tmp_path / 'state.json')
    monkeypatch.setattr(sys, 'argv', ['hourly-updates'])
    updates.STATE.write_text(json.dumps(dict(thread_id=updates.THREAD, cwd=str(updates.ROOT), stopped=True)))
    monkeypatch.setattr(updates, 'Rpc', lambda: (_ for _ in ()).throw(AssertionError('connected')))
    updates.main()
