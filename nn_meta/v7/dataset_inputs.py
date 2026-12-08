"""Observed-data adapters for the V7 production assembly worker.

Dated option sessions are explicit inputs. This reader never applies today's
ETF hours to earlier dates. Receipt integrity does not itself establish that a
session rule, corporate-action review or physical outcome passed campaign gates.
"""
from bisect import bisect_left
from collections import OrderedDict
from functools import lru_cache
import json
from pathlib import Path

import pandas as pd

from nn_meta.v7.storage import identity, sha, verify
from nn_meta.v7.execution import CaptureUnavailable
from nn_meta.v7.quote_archive import QuoteArchive


class DatasetQuoteArchive(QuoteArchive):
    """Join bounded capture exports with one global payload cache, no overlaps."""
    def __init__(self, roots, *, cache_shards=8):
        roots = [roots] if isinstance(roots,(str,Path)) else list(roots)
        if not roots or type(cache_shards) is not int or cache_shards<1:
            raise ValueError('Explicit quote archives and positive cache bound required')
        self.roots = tuple(Path(p).resolve() for p in roots)
        if len(set(self.roots))!=len(self.roots):raise ValueError('Duplicate quote archive')
        self.root,self.cache_shards = self.roots[0],cache_shards
        self.cache,self.groups,self.owners = OrderedDict(),{},{}
        for root in self.roots:
            archive = QuoteArchive(root,cache_shards=1)
            self.policy = archive.policy
            for key,group in archive.groups.items():
                for capture in group:
                    cid = capture['capture_id']
                    if cid in self.owners:raise ValueError('Duplicate capture across quote archives')
                    self.owners[cid]=archive
                    self.groups.setdefault(key,[]).append(capture)
        for group in self.groups.values():
            group.sort(key=lambda c:c['start_ns'])
            if any(a['end_ns']>b['start_ns'] for a,b in zip(group,group[1:])):
                raise ValueError('Overlapping quote archives require explicit reconciliation')

    def _read(self,capture):
        cid = capture['capture_id']
        if cid not in self.cache:
            owner = self.owners[cid]
            self.cache[cid]=owner._read(capture)
            owner.cache.clear()
            while len(self.cache)>self.cache_shards:self.cache.popitem(last=False)
        self.cache.move_to_end(cid)
        return self.cache[cid]


def bind_store(root, inputs):
    root = Path(root).resolve()
    doc = verify(root)
    for name,digest in {str(root/'complete.json'):sha(root/'complete.json'),
                        **{str(root/n):h for n,h in doc['files'].items()}}.items():
        if name in inputs and inputs[name]!=digest:raise ValueError('Conflicting dataset input binding')
        inputs[name]=digest
    return doc


class DatedOptionSessions:
    """Exact root/date session schedule with retained per-rule source bindings."""
    def __init__(self, path, calendar):
        self.path, self.calendar = Path(path).resolve(), calendar
        self.inputs = {}
        bind_store(self.path,self.inputs)
        doc = json.loads((self.path/'sessions.json').read_text())
        if doc.get('schema')!='v7-dated-option-sessions-v1' or not doc.get('rules'):
            raise ValueError('Explicit dated option-class rules required')
        self.rules = doc['rules']
        for rule in self.rules.values():
            if not rule.get('sources') or not rule.get('description'):
                raise ValueError('Option session rule lacks retained source evidence')
            for p,h in rule['sources'].items():
                if sha(p)!=h:raise ValueError('Dated session rule source changed')
                if p in self.inputs and self.inputs[p]!=h:raise ValueError('Session evidence conflict')
                self.inputs[p]=h
        self.sessions = {}
        for row in doc['sessions']:
            key = row['symbol'],row['date']
            if key in self.sessions or row['rule_id'] not in self.rules:
                raise ValueError('Duplicate or unbound option session')
            rule = self.rules[row['rule_id']]
            if (not rule['start']<=row['date']<=rule['end'] or row['symbol'] not in rule['symbols']):
                raise ValueError('Option session lies outside its dated rule scope')
            bounds = calendar.bounds(row['date'])
            if bounds is None:raise ValueError('Option regular session lacks exchange-calendar date')
            opening,closing = [t.tz_localize('UTC').value for t in bounds]
            if (type(row['open_ns']) is not int or type(row['close_ns']) is not int
                    or row['open_ns']!=opening or row['close_ns'] not in (closing,closing+900_000_000_000)):
                raise ValueError('Unsupported or inconsistent regular option session')
            self.sessions[key]=row

    def at(self, symbol, day):
        symbol = symbol.replace('.','')
        if (symbol,day) not in self.sessions:
            raise CaptureUnavailable(f'Dated regular option session missing: {symbol} {day}')
        return self.sessions[symbol,day]

    def cutoff(self, contract):
        from options.data.provider import parse_occ_symbol
        root,expiry,_,_ = parse_occ_symbol(contract)
        day = expiry.isoformat()
        if day>self.calendar.end:
            raise CaptureUnavailable('Option expiry exceeds captured exchange calendar')
        final = max((d for d in self.calendar.sessions if d<=day),default=None)
        if final is None:raise CaptureUnavailable('Option expiry precedes captured exchange calendar')
        return self.at(root,final)['close_ns']-900_000_000_000


class ObservedOptions:
    """Shared selection, causal tick features and actual midpoint path replay."""
    def __init__(self, join, demand, archive, references, sessions, *, tick_policy,
                 inputs, stock_archive=None):
        from nn_meta.v7.provenance import runtime_manifest
        self.join,self.demand,self.archive,self.references,self.sessions=join,demand,archive,references,sessions
        self.tick_policy,self.stock_archive=tick_policy,stock_archive
        self.inputs = dict(inputs)
        self.inputs.update(sessions.inputs)
        self.inventory = {}
        quote_roots = getattr(archive,'roots',(archive.root,))
        for root in (*quote_roots,references.root):
            root = Path(root).resolve()
            paths = sorted(root.rglob('complete.json'))
            self.inventory[str(root)] = [str(p) for p in paths]
            for p in paths:bind_store(p.parent,self.inputs)
        for root in quote_roots:
            self.inputs[str(root/'requests.json')]=sha(root/'requests.json')
        for reference in tick_policy['condition_references']:
            self.inputs[reference['path']]=reference['sha256']
        self.declaration = dict(schema='v7-observed-dataset-inputs-v1',inputs=self.inputs,
            demand_identity=identity(demand.declaration),tick_policy=tick_policy,
            capture_inventory=self.inventory,
            start=join.proposals.declaration['start'],end=join.proposals.declaration['end'],
            runtime=runtime_manifest(),physical_fallback='unresolved until funded physical adapter completes')
        expected = str(join.proposals.path.resolve())
        if expected not in demand.declaration['proposal_stores']:
            raise ValueError('Entry demand belongs to a different proposal store')
        self.verify_bindings()

    def verify_bindings(self):
        from nn_meta.v7.provenance import runtime_manifest
        self.demand.verify_bindings()
        if (any(sha(p)!=h for p,h in self.inputs.items())
                or any([str(p) for p in sorted(Path(root).rglob('complete.json'))]!=paths
                       for root,paths in self.inventory.items())
                or runtime_manifest()!=self.declaration['runtime']):
            raise ValueError('Observed dataset inputs or runtime changed')

    @lru_cache(maxsize=4)
    def _chain(self,symbol):
        from nn_meta.v7.chain import ObservedChain
        return ObservedChain(self.demand.declaration['chain'],symbol)

    def _select(self,proposal,target,clock):
        t = pd.Timestamp(clock,tz='UTC')
        pos = self.join.raw_available.searchsorted(t,side='right')-1
        if pos<0 or clock-self.join.raw_available[pos].value>60_000_000_000:return None
        day = t.tz_convert('America/New_York').date().isoformat()
        routing = self.join.proposals.declaration['symbols_by_date']
        if routing is not None and routing.get(day)!=proposal['symbol']:
            raise CaptureUnavailable('Held option crosses a stock ticker/lifecycle boundary')
        chosen = self._chain(proposal['symbol']).select(t.tz_convert('America/New_York').date(),float(self.join.raw.Close.iloc[pos]),
                                                       proposal['right'],target)
        return chosen['ticker'].removeprefix('O:') if chosen else None

    @lru_cache(maxsize=2)
    def _clocks(self,symbol):
        clocks = []
        for day in sorted(self.sessions.calendar.sessions):
            if self.declaration['start']<=day<=self.declaration['end']:
                session = self.sessions.sessions.get((symbol.replace('.',''),day))
                if session is not None:
                    opening,closing = session['open_ns'],session['close_ns']
                else:
                    # Candidate observation clocks are not proof of class hours.
                    # Replay calls at() before reading any quote in an unknown
                    # session and fails coverage there. Do not reject an earlier fully
                    # closed path because an unrelated future session is absent.
                    o,c = self.sessions.calendar.bounds(day)
                    opening,closing = o.tz_localize('UTC').value,c.tz_localize('UTC').value+900_000_000_000
                clocks.extend(range(opening+60_000_000_000,closing+1,60_000_000_000))
        return clocks

    @lru_cache(maxsize=256)
    def _ticks(self,symbol,contract,decision,minutes):
        from nn_meta.v7.tick_features import features
        day = pd.Timestamp(decision,tz='UTC').tz_convert('America/New_York').date().isoformat()
        return features(self.archive,self.references,symbol=symbol,contract=contract,
            decision_ns=decision,minutes=minutes,
            session_open_ns=self.sessions.at(symbol,day)['open_ns'],policy=self.tick_policy)

    def _underlying_midpoint(self,symbol,clock):
        if self.stock_archive is None:
            raise CaptureUnavailable('ITM expiry needs captured Alpaca stock quotes')
        # StockQuoteTape.mark deliberately returns a conservative bid for the
        # physical stock ledger. Expiry classification needs both validated
        # sides of that exact same quote, not a separately fetched observation.
        archive = self.stock_archive
        tape = archive._tape(symbol,max(0,clock-archive.policy.max_mark_age_ns),clock+1)
        mark = tape.mark(clock)
        if mark['security_id']!=self.join.proposals.declaration['security_id']:
            raise ValueError('Expiry stock quote belongs to a different security identity')
        position = int(tape.stamps.searchsorted(mark['sip_timestamp']))
        row = tape._quote(position)
        if row is None:raise ValueError('Previously validated stock quote changed')
        return {**mark,'ask':float(row['ap']),'price':(float(row['bp'])+float(row['ap']))/2.}

    def observe(self,proposal,target):
        from nn_meta.v7.replay import replay
        selection = self.demand.lookup(proposal,target_dte=target)
        result = dict(status=selection['status'],contract=selection['contract'],selection=selection)
        if selection['status']!='selected':return result
        try:
            ticks,evidence = self._ticks(proposal['symbol'],selection['contract'],proposal['decision_ns'],
                                         proposal['signal_minutes'])
        except (CaptureUnavailable,FileNotFoundError) as exc:
            return {**result,'status':'feature_capture_missing','error':str(exc)}
        result.update(ticks=ticks,tick_evidence=evidence)
        try:
            chosen = self._select(proposal,target,proposal['decision_ns'])
            if chosen!=selection['contract']:raise ValueError('Replay selection differs from frozen entry demand')
            clocks = self._clocks(proposal['symbol'])
            def close(clock):
                day = pd.Timestamp(clock,tz='UTC').tz_convert('America/New_York').date().isoformat()
                return self.sessions.at(proposal['symbol'],day)['close_ns']
            # Missing metadata is an explicit capture gap, not a standard contract.
            parent = self.references
            class References:
                def standard(self,contract,day):
                    try:return parent.standard(contract,day)
                    except FileNotFoundError as exc:raise CaptureUnavailable(str(exc)) from exc
            path = replay(proposal,clocks[bisect_left(clocks,proposal['decision_ns']):],
                self.archive,References(),select_contract=lambda t:self._select(proposal,target,t),
                expiry_cutoff=self.sessions.cutoff,session_close=close,
                underlying_mark=self._underlying_midpoint)
            return {**result,'status':path['status'],'replay':path}
        except CaptureUnavailable as exc:
            return {**result,'status':'execution_capture_missing','error':str(exc)}


def load_worker(manifest, minutes):
    """Load concrete captured inputs; never substitute synthetic daily/tick rows."""
    from nn_meta.session_calendar import SessionCalendar
    from nn_meta.v7.proposal_store import StoredProposals
    from nn_meta.v7.stored_rows import StoredFeatureRows
    from nn_meta.v7.entry_demand import EntryDemand
    from nn_meta.v7.sectors import SectorStore
    from nn_meta.v7.contracts import ContractReferences
    from nn_meta.v7.stock_quotes import StockQuoteArchive
    inputs = {str(Path(manifest).resolve()):sha(manifest)}
    doc = json.loads(Path(manifest).read_text())
    if doc.get('schema')!='v7-dataset-worker-v1':raise ValueError('Versioned dataset worker manifest required')
    store = StoredProposals(Path(doc['proposal_root'])/str(minutes)/'proposals')
    root = Path(__file__).resolve().parents[2]
    active = root/'docs/specs/V7_ACTIVE_INPUTS_20220315_OPTION_RISK.json'
    if not any(Path(p).resolve()==active and h==sha(active) for p,h in store.features.declaration['inputs'].items()):
        raise ValueError('Dataset proposals do not bind the active execution/data policy')
    if not store.features.report['full_timeframe_catalog']:
        raise ValueError('Production assembly requires the complete registered variant catalog')
    for root in (store.path,store.features.path):
        for complete in root.rglob('complete.json'):bind_store(complete.parent,inputs)
    inputs.update(store.features.declaration['inputs']);inputs.update(store.features.declaration['sources'])
    for key in ('daily','sectors','demand','sessions','calendar'):
        bind_store(doc[key],inputs)
    daily_root = Path(doc['daily'])
    daily_inputs = json.loads((daily_root/'inputs.json').read_text())
    inputs.update(daily_inputs)
    daily = pd.read_parquet(daily_root/'daily.parquet')
    if daily.attrs.get('daily_contract')!='v7-causal-daily-v1':
        raise ValueError('Captured causal daily context required; legacy daily path is not admitted')
    sector_store = SectorStore(doc['sectors'])
    inputs.update(sector_store.report['sources'])
    sectors = sector_store.for_security(store.declaration['security_id'])
    join = StoredFeatureRows(store,daily,sectors=sectors,inputs=dict(inputs))
    demand = EntryDemand(doc['demand'])
    inputs.update(demand.declaration['inputs'])
    original = SessionCalendar(store.features.declaration['calendar'])
    calendar_root = Path(doc['calendar'])
    calendar_doc = json.loads((calendar_root/'calendar.json').read_text())
    if (calendar_doc.get('provider')!='alpaca_calendar'
            or calendar_doc['sessions']!=json.loads((calendar_root/'calendar.raw.json').read_text())):
        raise ValueError('Captured extended Alpaca calendar required')
    calendar = SessionCalendar(calendar_doc)
    if (calendar.start>original.start or calendar.end<=original.end
            or {d:b for d,b in calendar.sessions.items() if original.start<=d<=original.end}!=original.sessions):
        raise ValueError('Extended dataset calendar differs from captured stock sessions')
    expected_days = sorted(d for d in calendar.sessions if store.declaration['start']<=d<=store.declaration['end'])
    if daily.source_date.tolist()!=expected_days:
        raise ValueError('Daily context must explicitly cover every source session in this build')
    days = sorted(calendar.sessions)
    next_open = {d:calendar.bounds(days[i+1])[0].tz_localize('UTC').value for i,d in enumerate(days[:-1])}
    if (daily.index.tz is None or daily.index.asi8.tolist()!=[next_open[d] for d in expected_days]
            or not daily.security_id.eq(store.declaration['security_id']).all()):
        raise ValueError('Daily context identity or next-session availability differs')
    sessions = DatedOptionSessions(doc['sessions'],calendar)
    archive = DatasetQuoteArchive(doc['quotes'])
    for root in archive.roots:inputs[str(root/'requests.json')]=sha(root/'requests.json')
    # Bind every supplied completed shard, retaining uncaptured requests as gaps.
    for directory in (*archive.roots,Path(doc['references'])):
        for complete in directory.rglob('complete.json'):bind_store(complete.parent,inputs)
    for directory in doc.get('stock_quotes',[]):
        capture = bind_store(directory,inputs)['capture']
        inputs.update(capture['evidence'])
    stock = StockQuoteArchive(doc.get('stock_quotes',[]),calendar=calendar)
    references = ContractReferences(doc['references'])
    policy_path = Path(doc['tick_policy'])
    inputs[str(policy_path)]=sha(policy_path)
    policy = json.loads(policy_path.read_text())
    engine = ObservedOptions(join,demand,archive,references,sessions,
        tick_policy=policy,inputs=inputs,stock_archive=stock)
    return join,engine,inputs
