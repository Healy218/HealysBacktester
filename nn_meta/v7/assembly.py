"""Resume bounded proposal-to-training shards without dropping unresolved cases.

Every proposal has five separately identified target-DTE outcomes. Feature rows
are admitted only after the actual selected contract's tick window is covered.
Labels retain the observed replay and its execution horizon; missing
captures, failed execution and censoring never become zero-return examples.
"""
from collections import Counter
from itertools import islice
import gzip
import json
from pathlib import Path
import shutil

import numpy as np
import pandas as pd

from nn_meta.v7.entry_demand import TARGETS
from nn_meta.v7.factorized import write_shard, FactorizedRows, MAX_ROWS
from nn_meta.v7.proposal_store import _disk
from nn_meta.v7.rows import schema
from nn_meta.v7.storage import identity, sha, verify, receipt, transaction

FORMAT = 'v7-observed-assembly-v1'


def row_id(proposal, target):
    return identity(dict(schema=FORMAT, proposal_id=proposal['proposal_id'], target_dte=target))


def _json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False)+'\n')


def _metadata(records):
    frame = pd.DataFrame(records)
    # Nullable integer nanoseconds must never pass through a float64 array.
    for name in ('decision_ns', 'label_end_ns'):
        frame[name] = pd.array([r[name] for r in records], dtype='Int64')
    return frame


def assemble(output, join, observations, *, inputs, reserve_bytes, proposals_per_chunk=512):
    """Consume all stored proposals; checkpoint numerical rows and their evidence.

    ``observations`` implements selection/tick capture/replay (ObservedOptions),
    with a bound declaration and verify_bindings(). It is never a label fixture
    in the CLI. Production CLI requires all four timeframes; this function owns
    one immutable timeframe partition so workers can run independently.
    """
    if (type(proposals_per_chunk) is not int or not 1 <= proposals_per_chunk <= MAX_ROWS//len(TARGETS)
            or not inputs or any(sha(p)!=h for p,h in inputs.items())):
        raise ValueError('Bounded chunks and unchanged assembly inputs required')
    store = join.proposals
    if store.declaration['entry_eligibility'] is None:
        raise ValueError('Assembly requires dated proposal entry eligibility')
    join.verify_bindings(); observations.verify_bindings()
    sources = {str(Path(__file__).with_name(n)):sha(Path(__file__).with_name(n)) for n in
               ('assembly.py','factorized.py','rows.py','stored_rows.py','dataset_inputs.py')}
    declaration = dict(schema=FORMAT, proposal_identity=store.fingerprint,
        proposal_summary_sha256=sha(store.path/'summary/complete.json'),
        feature_join=join.binding, observations=observations.declaration,
        inputs=inputs, sources=sources, proposals_per_chunk=proposals_per_chunk,
        targets=list(TARGETS), feature_columns=list(schema()))
    fingerprint = identity(declaration)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)

    def guards():
        join.verify_bindings(); observations.verify_bindings()
        if any(sha(p)!=h for p,h in {**inputs,**sources}.items()):
            raise ValueError('Assembly source or input changed')

    if (output/'declaration').exists():
        verify(output/'declaration', expected_identity=fingerprint)
    else:
        with transaction(output/'declaration') as temp:
            _json(temp/'declaration.json', declaration)
            receipt(temp, dict(identity=fingerprint))
    if (output/'summary').exists():
        return verify_assembly(output, expected_identity=fingerprint)
    stream = store.rows(batch_size=proposals_per_chunk)
    parts, total, statuses = [], Counter(dict(proposals=0,outcomes=0,feature_rows=0,complete_labels=0)), Counter()
    ordinal = 0
    while batch := list(islice(stream, proposals_per_chunk)):
        _disk(output, reserve_bytes)
        batch_identity = identity(dict(parent=fingerprint, ordinal=ordinal, proposals=batch))
        destination = output/'chunks'/f'{ordinal:07d}'
        if destination.exists():
            verify(destination, expected_identity=batch_identity)
            report = json.loads((destination/'report.json').read_text())
        else:
            vectors, metadata, outcomes, lineage = [], [], [], []
            # Stream potentially long paths immediately; retain only their hashes.
            evidence = set()
            with transaction(destination) as temp:
                with gzip.open(temp/'observations.jsonl.gz','wt') as tape:
                    for proposal in batch:
                        for target in TARGETS:
                            result = observations.observe(proposal, target)
                            rid = row_id(proposal, target)
                            status = result['status']
                            path = result.get('replay')
                            end = path.get('label_end_ns') if path else None
                            complete = bool(path and path['label_complete'])
                            if complete and (type(end) is not int or end < proposal['decision_ns']
                                             or not np.isfinite(path['net_return'])):
                                raise ValueError('Complete label lacks an exact horizon or finite return')
                            if not complete and path and (end is not None or path.get('net_return') is not None):
                                raise ValueError('Unresolved replay cannot supply a training target')
                            ev = {k:v for k,v in result.items() if k!='ticks'}
                            digest = identity(ev)
                            if digest not in evidence:
                                tape.write(json.dumps(dict(identity=digest,value=ev),allow_nan=False)+'\n')
                                evidence.add(digest)
                                _disk(output,reserve_bytes)
                            record = dict(row_id=rid, proposal_id=proposal['proposal_id'],
                                security_id=proposal['security_id'], symbol=proposal['symbol'],
                                variant_id=proposal['variant_id'], signal_minutes=proposal['signal_minutes'],
                                target_dte=target, decision_ns=proposal['decision_ns'],
                                contract=result.get('contract'), status=status,
                                evidence_identity=digest, feature_complete='ticks' in result,
                                label_complete=complete, label_end_ns=end,
                                net_return=path['net_return'] if complete else None,
                                mark_coverage_complete=bool(path and path['mark_coverage_complete']))
                            if 'ticks' in result:
                                vector = join.row(proposal,ticks=result['ticks'],target_dte=target)
                                if vector.attrs.get('contract')!=result['contract']:
                                    raise ValueError('Feature contract differs from observed execution selection')
                                if path and path.get('fills') and path['fills'][0]['contract']!=result['contract']:
                                    raise ValueError('Label entered a different feature contract')
                                vector.name = rid
                                vectors.append(vector); metadata.append(record)
                                lineage.append(dict(row_id=rid,**vector.attrs))
                            elif complete:
                                raise ValueError('A label cannot precede its required tick-feature coverage')
                            outcomes.append(record)
                if len({r['row_id'] for r in outcomes})!=len(outcomes):
                    raise ValueError('Duplicate proposal/target identity in assembly')
                counts = dict(proposals=len(batch), outcomes=len(outcomes), feature_rows=len(vectors),
                              complete_labels=sum(r['label_complete'] for r in outcomes))
                report = dict(counts=counts, statuses=dict(Counter(r['status'] for r in outcomes)))
                _metadata(outcomes).to_parquet(temp/'outcomes.parquet', index=False)
                if vectors:
                    write_shard(temp/'rows', pd.DataFrame(vectors,columns=schema()),
                                _metadata(metadata), input_identity=batch_identity)
                with gzip.open(temp/'lineage.jsonl.gz','wt') as f:
                    for record in lineage:f.write(json.dumps(record,allow_nan=False)+'\n')
                _json(temp/'report.json', report)
                receipt(temp, dict(identity=batch_identity))
        if report['counts']['proposals']!=len(batch) or report['counts']['outcomes']!=len(batch)*len(TARGETS):
            raise ValueError('Checkpoint omitted proposal/target outcomes')
        parts.append(dict(ordinal=ordinal,receipt_sha256=sha(destination/'complete.json'),
                          identity=batch_identity,**report))
        total.update(report['counts']); statuses.update(report['statuses'])
        ordinal += 1
    if total['proposals']!=store.report['proposals'] or total['outcomes']!=total['proposals']*len(TARGETS):
        raise ValueError('Assembly proposal census differs from source')
    guards()
    report = dict(counts=dict(total),statuses=dict(statuses),parts=parts,
                  variants=store.report['variants'],research_ready=False,
                  scope='one security/timeframe; campaign readiness and shared portfolio remain separate')
    with transaction(output/'summary') as temp:
        _json(temp/'report.json', report)
        receipt(temp,dict(identity=fingerprint,research_ready=False))
    return verify_assembly(output,expected_identity=fingerprint)


def verify_assembly(path, *, expected_identity=None):
    """Verify checkpoint census and return paths directly consumable by folds."""
    path = Path(path)
    header = verify(path/'declaration',expected_identity=expected_identity)
    declaration = json.loads((path/'declaration/declaration.json').read_text())
    if declaration['schema']!=FORMAT or identity(declaration)!=header['identity']:
        raise ValueError('Assembly declaration differs')
    parents = {**declaration['inputs'],**declaration['sources'],
               **declaration['feature_join']['inputs'],**declaration['observations']['inputs']}
    if any(sha(p)!=h for p,h in parents.items()):
        raise ValueError('Assembly inputs or sources changed')
    verify(path/'summary',expected_identity=header['identity'])
    report = json.loads((path/'summary/report.json').read_text())
    totals = Counter(dict(proposals=0,outcomes=0,feature_rows=0,complete_labels=0))
    statuses, shards = Counter(), []
    for ordinal,part in enumerate(report['parts']):
        root = path/'chunks'/f'{ordinal:07d}'
        if part['ordinal']!=ordinal or sha(root/'complete.json')!=part['receipt_sha256']:
            raise ValueError('Assembly checkpoint changed or reordered')
        verify(root,expected_identity=part['identity'])
        facts = pd.read_parquet(root/'outcomes.parquet')
        counts = dict(proposals=len(facts)//len(TARGETS),outcomes=len(facts),
                      feature_rows=int(facts.feature_complete.sum()),
                      complete_labels=int(facts.label_complete.sum()))
        if (counts!=part['counts'] or facts.row_id.duplicated().any()
                or dict(Counter(facts.status))!=part['statuses']
                or any(sorted(g.target_dte)!=list(TARGETS) for _,g in facts.groupby('proposal_id'))):
            raise ValueError('Assembly outcomes do not reconcile')
        if counts['feature_rows']:
            store = FactorizedRows(root/'rows')
            metadata = pd.read_parquet(root/'rows/metadata.parquet')
            expected = facts.loc[facts.feature_complete].reset_index(drop=True)
            pd.testing.assert_frame_equal(metadata,expected)
            if len(store)!=len(metadata):raise ValueError('Numerical row census differs')
            shards.append(str((root/'rows').resolve()))
        totals.update(counts);statuses.update(part['statuses'])
    if dict(totals)!=report['counts'] or dict(statuses)!=report['statuses']:
        raise ValueError('Assembly summary counts differ')
    return {**report,'shards':shards}


def release_build_stores(path, *, feature_store, proposal_store):
    """Release proposal/feature build inputs after final rows are sealed.

    The assembly's factorized rows, outcomes and lineage are the durable
    downstream inputs.  Once assembly is complete, the signal matrices,
    causal epoch tables and compact proposal batches are no longer needed for
    fold reads.  An intent receipt makes a crash during deletion recoverable;
    the completed release receipt records the exact parents and released
    footprint.  This function only accepts explicit directories, never a
    broad parent or workspace path.
    """
    path = Path(path)
    feature_store, proposal_store = Path(feature_store), Path(proposal_store)
    if feature_store == proposal_store:
        raise ValueError('Distinct feature and proposal stores required')
    if feature_store.parent == feature_store or proposal_store.parent == proposal_store:
        raise ValueError('Invalid build-store path')
    release = path/'release'
    intent = release/'intent.json'
    complete = release/'complete.json'
    if complete.exists():
        return json.loads(complete.read_text())
    def files(root):
        return {str(p.relative_to(root)): {'bytes': p.stat().st_size, 'sha256': sha(p)}
                for p in sorted(root.rglob('*')) if p.is_file()}
    if intent.exists() and (not feature_store.is_dir() or not proposal_store.is_dir()):
        recorded = json.loads(intent.read_text())
        for key, store in (('feature_files', feature_store), ('proposal_files', proposal_store)):
            if store.is_dir() and files(store) != recorded[key]:
                raise ValueError('Release recovery found changed build-store files')
        for store in (feature_store, proposal_store):
            if store.is_dir():
                shutil.rmtree(store)
        if feature_store.exists() or proposal_store.exists():
            raise ValueError('Release recovery could not remove a build store')
        report = dict(schema='v7-build-store-release-v1', released=True, research_ready=False,
                      assembly_summary_sha256=recorded['assembly_summary_sha256'], parents=recorded,
                      released_bytes=sum(v['bytes'] for group in
                          (recorded['feature_files'], recorded['proposal_files']) for v in group.values()))
        receipt(release, {'identity': identity(report), **report})
        return report
    if not feature_store.is_dir() or not proposal_store.is_dir():
        raise ValueError('Explicit existing feature and proposal stores required')
    if release.exists() and not intent.exists():
        raise ValueError('Incomplete release record cannot be resumed safely')
    verify_assembly(path)
    declaration = json.loads((path/'declaration/declaration.json').read_text())
    proposal_header = verify(proposal_store/'declaration')
    proposal_declaration = json.loads((proposal_store/'declaration/declaration.json').read_text())
    if (proposal_header['identity'] != declaration['proposal_identity']
            or proposal_declaration.get('feature_store') != str(feature_store.resolve())
            or sha(proposal_store/'summary/complete.json') != declaration['proposal_summary_sha256']):
        raise ValueError('Build stores do not match the sealed assembly parents')
    if not release.exists():
        release.mkdir()
    parents = {'feature_store': str(feature_store.resolve()),
               'proposal_store': str(proposal_store.resolve()),
               'feature_summary_sha256': sha(feature_store/'summary/complete.json'),
               'proposal_summary_sha256': sha(proposal_store/'summary/complete.json'),
               'feature_files': files(feature_store), 'proposal_files': files(proposal_store),
               'assembly_identity': identity(declaration),
               'assembly_summary_sha256': sha(path/'summary/complete.json')}
    if intent.exists():
        recorded = json.loads(intent.read_text())
        if identity(recorded) != identity(parents):
            raise ValueError('Release intent differs; build stores changed during recovery')
    else:
        intent.write_text(json.dumps(parents, indent=2, sort_keys=True)+'\n')
    shutil.rmtree(feature_store)
    shutil.rmtree(proposal_store)
    report = dict(schema='v7-build-store-release-v1', released=True, research_ready=False,
                  assembly_summary_sha256=parents['assembly_summary_sha256'],
                  parents=parents, released_bytes=sum(v['bytes'] for group in
                      (parents['feature_files'], parents['proposal_files']) for v in group.values()))
    receipt(release, {'identity': identity(report), **report})
    return report
