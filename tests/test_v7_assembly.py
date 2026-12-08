import gzip
import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from nn_meta.v7.assembly import assemble,release_build_stores,verify_assembly,row_id
from nn_meta.v7.dataset_inputs import ObservedOptions,DatedOptionSessions,DatasetQuoteArchive
from nn_meta.v7.entry_demand import build_entry_demand,EntryDemand,TARGETS
from nn_meta.v7.factorized import FactorizedRows
from nn_meta.v7.rows import DAILY,schema
from nn_meta.v7.stored_rows import StoredFeatureRows
from nn_meta.v7.sectors import DatedSectors
from nn_meta.v7.storage import receipt,sha
from tests.test_v7_entry_demand import fixture


def inputs_at(tmp_path,*,missing_trades=False):
    from nn_meta.session_calendar import SessionCalendar
    from nn_meta.option_tick_dataset import feature_policy
    from nn_meta.v7.quote_archive import QuoteArchive
    from nn_meta.v7.contracts import ContractReferences
    from nn_meta.v7.quotes import capture_union
    from options.data.massive_ticks import canonical_bytes
    store,chain=fixture(tmp_path)
    build_entry_demand(tmp_path/'demand',[store],chain,reserve_bytes=0,expected_timeframes=(5,))
    demand=EntryDemand(tmp_path/'demand')
    source=tmp_path/'contexts.json';source.write_text('unit fixture daily, sessions and sector facts')
    inputs={str(source):sha(source)}
    daily=pd.DataFrame([dict(**dict.fromkeys(DAILY,.2),source_date='2022-03-15',security_id='fixture')],
                      index=pd.DatetimeIndex(['2022-03-16T13:30Z']))
    sectors=DatedSectors(pd.DataFrame([dict(date=d,security_id='fixture',sector='tech',
        available_ns=pd.Timestamp(d+'T13:30Z').value,reference_date='2022-03-14',reason='fixture',
        source_receipt='fixture',source_sha256='fixture') for d in ['2022-03-15','2022-03-16']]),
        security_id='fixture')
    join=StoredFeatureRows(store,daily,sectors=sectors,inputs=inputs)
    calendar=SessionCalendar(dict(coverage_start='2022-03-15',coverage_end='2022-03-18',
        sessions=[dict(date=d,open='09:30',close='16:00') for d in
                  ['2022-03-15','2022-03-16','2022-03-17','2022-03-18']]))
    session_root=tmp_path/'sessions';session_root.mkdir()
    sessions=[]
    for d in sorted(calendar.sessions):
        o,c=calendar.bounds(d)
        sessions.append(dict(symbol='OLD',date=d,open_ns=o.tz_localize('UTC').value,
                             close_ns=c.tz_localize('UTC').value,rule_id='fixture'))
    (session_root/'sessions.json').write_text(json.dumps(dict(schema='v7-dated-option-sessions-v1',
        rules={'fixture':dict(description='fictional unit-test ordinary option',sources=inputs,
            start='2022-03-15',end='2022-03-18',symbols=['OLD'])},sessions=sessions)))
    receipt(session_root,dict(identity='fixture'))
    schedule=DatedOptionSessions(session_root,calendar)
    contract='OLD220318C00100000'
    refs=tmp_path/'references'
    for day in ('2022-03-15','2022-03-16'):
        p=refs/contract/day;p.mkdir(parents=True)
        (p/'response.json').write_text(json.dumps(dict(status='OK',results=dict(ticker='O:'+contract,
            underlying_ticker='OLD',expiration_date='2022-03-18',contract_type='call',strike_price=100.,
            shares_per_contract=100,exercise_style='american',primary_exchange='XCBO'))))
        receipt(p,dict(query=dict(path='/v3/reference/options/contracts/O:'+contract,params=dict(as_of=day)),http_status=200))
    quotes=tmp_path/'quotes';quotes.mkdir()
    lo=pd.Timestamp('2022-03-15T13:30Z').value;hi=pd.Timestamp('2022-03-15T20:00Z').value
    plan=capture_union([dict(request_id=k,contract=contract,kind=k,start_ns=lo,end_ns=hi)
                        for k in ('quotes','trades')])
    (quotes/'requests.json').write_text(json.dumps(plan))
    stop=pd.Timestamp('2022-03-15T14:00Z').value
    for capture in plan['captures']:
        if missing_trades and capture['kind']=='trades':continue
        p=quotes/capture['capture_id'];p.mkdir()
        records=[]
        for clock in range(capture['start_ns'],capture['end_ns'],10_000_000_000):
            price=1. if clock<stop else .8
            if capture['kind']=='quotes':
                records.append(dict(sip_timestamp=clock,bid_price=price-.01,ask_price=price+.01,bid_size=10,ask_size=10))
            else:records.append(dict(sip_timestamp=clock,price=price,size=1,conditions=[209]))
        manifest=dict(schema='massive-option-ticks-v1',provider='massive',contract='O:'+contract,
            kind=capture['kind'],start_ns=capture['start_ns'],end_ns=capture['end_ns'],complete=True,
            records=len(records),records_sha256=hashlib.sha256(canonical_bytes(records)).hexdigest())
        (p/'records.json.gz').write_bytes(gzip.compress(canonical_bytes(records)))
        (p/'capture.json').write_bytes(canonical_bytes(manifest))
        receipt(p,dict(identity=capture['capture_id'],capture=capture))
    condition=tmp_path/'conditions.json';condition.write_text('{"fixture":209}')
    policy=feature_policy(allowed_trade_conditions=[209],condition_reference_paths=[condition],condition_policy_id='fixture')
    engine=ObservedOptions(join,demand,QuoteArchive(quotes),ContractReferences(refs),schedule,
                           tick_policy=policy,inputs=inputs)
    return join,engine,inputs


def test_real_component_path_to_all_targets_and_float32_shards(tmp_path,monkeypatch):
    join,engine,inputs=inputs_at(tmp_path)
    output=tmp_path/'assembled'
    report=assemble(output,join,engine,inputs=inputs,reserve_bytes=0,proposals_per_chunk=11)
    assert report['counts']['outcomes']==5*join.proposals.report['proposals']
    assert report['counts']['complete_labels']>0
    assert report['statuses']['no_contract']>0
    assert report['statuses']['option_midpoint_stop']>0
    assert not report['research_ready']
    facts=pd.concat([pd.read_parquet(p/'outcomes.parquet') for p in sorted((output/'chunks').iterdir())])
    proposals={p['proposal_id']:p for p in join.proposals.rows()}
    assert set(facts.row_id)=={row_id(p,t) for p in proposals.values() for t in TARGETS}
    assert facts.label_end_ns.dtype==pd.Int64Dtype()
    assert facts.loc[~facts.label_complete,'net_return'].isna().all()
    for path in report['shards']:
        store=FactorizedRows(path)
        metadata=pd.read_parquet(path+'/metadata.parquet')
        for i,row in metadata.iterrows():
            proposal=proposals[row.proposal_id]
            observed=engine.observe(proposal,int(row.target_dte))
            expected=join.row(proposal,ticks=observed['ticks'],target_dte=int(row.target_dte))
            np.testing.assert_array_equal(store.take(np.array([i]))[0],expected.to_numpy(dtype=np.float32))
    released = release_build_stores(output, feature_store=join.proposals.features.path,
                                    proposal_store=join.proposals.path)
    assert released['released'] and released['released_bytes'] > 0
    assert not join.proposals.features.path.exists()
    assert not join.proposals.path.exists()
    assert verify_assembly(output)['counts'] == report['counts']
    assert FactorizedRows(report['shards'][0]).take(np.array([0], dtype=np.int64)).shape[1] == len(schema())
    before={str(p):sha(p) for p in output.rglob('*') if p.is_file()}
    assert before == {str(p):sha(p) for p in output.rglob('*') if p.is_file()}
    first=output/'chunks/0000000/outcomes.parquet'
    first.write_bytes(b'changed')
    with pytest.raises(ValueError,match='integrity'):verify_assembly(output)


def test_partial_resume_reuses_chunks_and_preserves_missing_features(tmp_path,monkeypatch):
    join,engine,inputs=inputs_at(tmp_path,missing_trades=True)
    # A deliberately absent trade archive is a missing input, not an empty tape.
    original=engine.observe
    calls=[]
    def interrupted(*args):
        calls.append(1)
        if len(calls)==16:raise RuntimeError('interrupted fixture')
        return original(*args)
    monkeypatch.setattr(engine,'observe',interrupted)
    output=tmp_path/'assembled'
    with pytest.raises(RuntimeError,match='interrupted'):
        assemble(output,join,engine,inputs=inputs,reserve_bytes=0,proposals_per_chunk=3)
    first=output/'chunks/0000000/complete.json';digest=sha(first)
    monkeypatch.setattr(engine,'observe',original)
    report=assemble(output,join,engine,inputs=inputs,reserve_bytes=0,proposals_per_chunk=3)
    assert sha(first)==digest and report['shards']==[]
    assert report['statuses']['feature_capture_missing']>0
    assert report['counts']['outcomes']==5*join.proposals.report['proposals']
    assert report['counts']['complete_labels']==report['counts']['feature_rows']==0
    with pytest.raises(ValueError,match='identity'):
        assemble(output,join,engine,inputs=inputs,reserve_bytes=0,proposals_per_chunk=4)


def test_dated_option_schedule_requires_exact_rule_and_source(tmp_path):
    join,engine,inputs=inputs_at(tmp_path)
    from nn_meta.v7.execution import CaptureUnavailable
    with pytest.raises(CaptureUnavailable,match='missing'):engine.sessions.at('OTHER','2022-03-15')
    assert engine.sessions.cutoff('OLD220318C00100000')==pd.Timestamp('2022-03-18T19:45Z').value
    source=next(iter(inputs));open(source,'w').write('changed')
    with pytest.raises(ValueError,match='changed'):engine.verify_bindings()


def test_expiry_classification_uses_same_validated_alpaca_midpoint_and_identity():
    from types import SimpleNamespace
    from nn_meta.v7.execution import QuotePolicy,QuoteUnavailable
    from tests.test_v7_stock_quotes import tape,quote,ns
    stock=tape([quote('2022-05-05T13:30:01Z')])
    engine=object.__new__(ObservedOptions)
    engine.stock_archive=SimpleNamespace(policy=QuotePolicy(),_tape=lambda *a:stock)
    engine.join=SimpleNamespace(proposals=SimpleNamespace(declaration={'security_id':'apple'}))
    result=engine._underlying_midpoint('AAPL',ns('2022-05-05T13:30:02Z'))
    assert result['price']==100.05 and result['bid']==100. and result['ask']==100.1
    assert result['sip_timestamp']==ns('2022-05-05T13:30:01Z')
    with pytest.raises(QuoteUnavailable):engine._underlying_midpoint('AAPL',ns('2022-05-05T13:31Z'))
    engine.join.proposals.declaration['security_id']='another issuer'
    with pytest.raises(ValueError,match='security identity'):
        engine._underlying_midpoint('AAPL',ns('2022-05-05T13:30:02Z'))


def test_unused_future_session_does_not_block_an_earlier_completed_path(tmp_path):
    join,engine,_=inputs_at(tmp_path)
    engine.sessions.sessions.pop(('OLD','2022-03-16'))
    # No unknown future hours are used if an observed stop already closed it.
    p=next(p for p in join.proposals.rows() if p['right']=='C' and
           pd.Timestamp('2022-03-15T13:50Z').value<=p['decision_ns']<pd.Timestamp('2022-03-15T14:00Z').value)
    result=engine.observe(p,1)
    assert result['replay']['label_complete']
    assert result['replay']['label_end_ns']<pd.Timestamp('2022-03-16').value


def test_multiple_capture_exports_join_exact_windows_with_one_bounded_cache(tmp_path):
    from tests.test_v7_quote_archive import archive_at,CONTRACT
    first=archive_at(tmp_path/'first',[(0,20)])
    second=archive_at(tmp_path/'second',[(20,40)])
    archive=DatasetQuoteArchive([first.root,second.root],cache_shards=1)
    rows,manifest=archive.window(CONTRACT,'quotes',5,35)
    assert [r['sip_timestamp'] for r in rows]==[10,20,30]
    assert len(manifest['derived_from_captures'])==4
    assert len(archive.cache)==1 and all(not a.cache for a in archive.owners.values())
    with pytest.raises(ValueError,match='Duplicate'):DatasetQuoteArchive([first.root,first.root])
