from datetime import datetime, timezone
import json
import sqlite3

import pytest

from integrations.dashboard.v6_forward import collect_forward, collect_delivery, quote_evidence

NOW = datetime(2026, 9, 14, 15, 0, tzinfo=timezone.utc)


def fixture(tmp_path):
    state = tmp_path / "source"
    state.mkdir()
    (state / "status.json").write_text(json.dumps(dict(schema="v6-forward-status-v1",experimental=True,
        broker_orders=False,replay=False,status="recorded",phase="complete",checked_at=NOW.isoformat(),
        model_sha256="a" * 64)))
    (state / "relay.json").write_text(json.dumps(dict(status="sent",at=NOW.isoformat(),events=3)))
    quote=dict(contract="TEST261016C00100000",bid=1,ask=1.1,bid_size=1,ask_size=2,
        received_at=NOW.isoformat(),sip_timestamp_ns=int(NOW.timestamp()*1e9),
        receipt=dict(complete=True,page_sha256=["b"*64]))
    p=dict(entry_quote=quote,contract=quote['contract'],return_factor=1.2,size_fraction=.1,
           opened_at=NOW.isoformat(),rolls=0,strategy="ma")
    with sqlite3.connect(state / "portfolio.sqlite3") as db:
        db.executescript('CREATE TABLE metadata(key TEXT,value TEXT); CREATE TABLE positions(key TEXT,symbol TEXT,state TEXT,payload TEXT); CREATE TABLE cycles(bar TEXT,recorded_at TEXT,payload TEXT); CREATE TABLE events(key TEXT,recorded_at TEXT,kind TEXT,payload TEXT); CREATE TABLE outbox(status TEXT);')
        db.execute("INSERT INTO metadata VALUES('equity','1.02')")
        for key, s in [('open','open'),('closed','closed')]:
            db.execute('INSERT INTO positions VALUES(?,?,?,?)',(key,'TEST',s,json.dumps(p)))
        db.execute('INSERT INTO cycles VALUES(?,?,?)',('2026-09-14 14:30:00',NOW.isoformat(),json.dumps({'outcomes':[{'status':'opened'},{'status':'unfilled'}]})))
        db.execute("INSERT INTO outbox VALUES('exported')")
        leg=dict(exit_quote=quote,contract=quote['contract'],return_factor=1.2,reason='exit',trigger_at=NOW.isoformat())
        db.execute('INSERT INTO events VALUES(?,?,?,?)',('close',NOW.isoformat(),'close',json.dumps(leg)))
    return state


def test_realized_and_open_values_and_delivery_are_distinct(tmp_path):
    state=fixture(tmp_path)
    data=collect_forward(state,now=NOW)
    assert data['realizedContribution']==pytest.approx(.02)
    assert data['positions'][0]['realizedReturn'] is None
    assert data['positions'][0]['unrealizedReturn'] is None
    assert data['positions'][1]['realizedReturn']==pytest.approx(.2)
    assert data['quoteCoverage']==dict(observed=3,valid=3,withReceipts=3)
    assert data['recentCycles'][0]['unfilled']==1
    assert 'sent' not in data['outbox']


def test_journal_is_idempotent_and_preserves_failures(tmp_path):
    state=fixture(tmp_path); journal=tmp_path/'evidence.sqlite3'
    before=(state/'portfolio.sqlite3').read_bytes()
    for _ in range(2):
        data=collect_forward(state,now=NOW,evidence=journal)
    assert data['history']['samples']==1
    assert data['history']['uniqueQuotes']==3
    status=json.loads((state/'status.json').read_text());status['status']='failed'
    (state/'status.json').write_text(json.dumps(status))
    assert collect_forward(state,now=NOW,evidence=journal)['history']['failedPassesObserved']==1
    status['status']='recorded'; (state/'status.json').write_text(json.dumps(status))
    assert collect_forward(state,now=NOW,evidence=journal)['history']['failedPassesObserved']==1
    assert (state/'portfolio.sqlite3').read_bytes()==before


def test_rejects_replay_and_reports_missing_quote_evidence(tmp_path):
    state=fixture(tmp_path)
    data=quote_evidence('x','entry',{})
    assert not data['valid'] and not data['receiptPresent']
    status=json.loads((state/'status.json').read_text());status['replay']=True
    (state/'status.json').write_text(json.dumps(status))
    with pytest.raises(ValueError,match='forward paper'):
        collect_forward(state,now=NOW)


def test_server_acknowledgments_are_read_from_dispatcher(tmp_path):
    path=tmp_path/'queue.sqlite3'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE v6_notices(status TEXT,created_at TEXT)')
        db.executemany('INSERT INTO v6_notices VALUES(?,?)',[('sent',NOW.isoformat()),('pending',NOW.isoformat())])
    assert collect_delivery(path,now=NOW)['counts']=={'sent':1,'pending':1}


def test_stale_relay_does_not_claim_current_delivery(tmp_path):
    state=fixture(tmp_path)
    data=collect_forward(state,now=datetime(2026,9,15,tzinfo=timezone.utc))
    assert any('delivery is unconfirmed' in issue for issue in data['issues'])
