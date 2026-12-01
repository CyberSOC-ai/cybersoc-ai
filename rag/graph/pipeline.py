"""Graph preparation, verified database loading and incident-bound retrieval."""
from pathlib import Path
import re
import time

from ai.runtime.contracts import contract_validators, RunnerUnavailable, RunnerTimeout
from rag.vector.data import digest, identity, incidents, load, save, asset, manifest
from . import artifacts
from .etl import build_batch, documents_for, ROOT
from .load import load_batch, verify_loaded
from .retrieval import GraphRetriever


def build(release, output, config, raw_alerts=None):
    inputs, m = incidents(release, config)
    raw = {}
    if raw_alerts:
        # Raw detector input is explicit, local and incident-bound; never follow
        # raw_event_ref as an instruction to fetch a file or a URL.
        for incident in inputs:
            p = Path(raw_alerts)/(incident['incident_id']+'.json')
            if p.exists():
                if p.is_symlink() or p.stat().st_size > 65536:
                    raise ValueError('Invalid raw detector artifact')
                raw[incident['incident_id']] = p.read_bytes()
    batch, report = build_batch(release, config, raw_alerts=raw)
    docs = documents_for(release, config, batch)
    target = artifacts.destination(output, release, raw_alerts)
    save(target/'graph-batch.json', batch)
    save(target/'documents.json', docs)
    save(target/'coverage.json', report)
    save(target/'configuration.json', config)
    save(target/'inputs.json', inputs)
    # Persist the exact input and reference bytes needed by restoration/citations.
    used = {d['document_id'] for d in docs}
    sources = load(asset(release, m, 'knowledge/sources.json'))
    allowed = {s[k] for s in sources if s['document_id'] in used for k in ('text', 'snapshot')}
    allowed.add('knowledge/sources.json')
    allowed.update(a['path'] for a in m['assets'] if a['path'] == 'knowledge/notices.json'
                   or a['path'].startswith('knowledge/notices/'))
    if any(a['path'] == 'knowledge/graph-batch.json' for a in m['assets']):
        allowed.update(a['path'] for a in m['assets'] if a['path'].startswith('knowledge/'))
    for name in sorted(allowed):
        p = target/'source-data'/name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(asset(release, m, name).read_bytes())
    for iid, data in raw.items():
        p = target/'source-data'/'detector'/(iid+'.json')
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    artifacts.seal(target, {'kind': 'graph-build-v1', 'format_version': '1.0.0',
        'release_id': config['release_id'], 'release_manifest_sha256': config['release_manifest_sha256'],
        'configuration_sha256': identity(config), 'node_count': len(batch['nodes']),
        'relationship_count': len(batch['relationships']),
        'incident_assets': [a for a in m['assets'] if a['path'].startswith('incidents/inputs/')],
        'incident_hashes': {i['incident_id']: identity(i) for i in inputs}})
    return {'status': 'ok', 'nodes': len(batch['nodes']), 'relationships': len(batch['relationships']),
            'coverage': report}


def populate(build_path, output, store):
    batch, _, _, _ = artifacts.build_artifact(build_path)
    target = artifacts.destination(output, build_path)
    store.ready()
    load_batch(store, batch)
    counts = verify_loaded(store, batch)
    result = {'status': 'ok', 'build_sha256': digest(Path(build_path)/'manifest.json'), **counts}
    save(target/'receipt.json', result)
    artifacts.seal(target, {'kind': 'graph-load-v1'})
    return result


def retrieve(build_path, output, store, *, incident_path=None, case=None):
    batch, docs, config, m = artifacts.build_artifact(build_path)
    inputs = [load(incident_path)] if incident_path else load(Path(build_path)/'inputs.json')
    if case:
        inputs = [i for i in inputs if i['incident_id'] == case]
    if not inputs:
        raise ValueError('No matching incident')
    for incident in inputs:
        contract_validators(ROOT)['incident'].validate(incident)
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', incident['incident_id']):
            raise ValueError('Unsafe incident filename')
        expected = m['incident_hashes'].get(incident['incident_id'])
        if expected and expected != identity(incident):
            raise ValueError('Incident conflicts with indexed source identity')
    target = artifacts.destination(output, build_path)
    report = {'kind': 'graph-packets-v1', 'build_sha256': digest(Path(build_path)/'manifest.json'),
              'configuration_sha256': identity(config), 'cases': [], 'status': 'ok'}
    try:
        store.ready(read_only=True)
        verify_loaded(store, batch)
        retriever = GraphRetriever(store, docs, config, report['build_sha256'])
        for incident in inputs:
            started = time.monotonic()
            try:
                packet = retriever.search(incident)
            except (RunnerUnavailable, RunnerTimeout) as exc:
                packet = {'status': 'error', 'evidence': [], 'incident_id': incident['incident_id'],
                    'incident_sha256': identity(incident), 'build_sha256': report['build_sha256'],
                    'configuration_sha256': identity(config),
                    'error': {'code': 'timeout' if isinstance(exc, RunnerTimeout) else 'dependency_unavailable',
                              'message': 'Graph retrieval did not complete.', 'retryable': True}}
                report['status'] = 'completed_with_failures'
            packet.update(incident=incident, elapsed_seconds=time.monotonic()-started)
            save(target/(incident['incident_id']+'.json'), packet)
            report['cases'].append({'incident_id': incident['incident_id'], 'status': packet['status']})
    except BaseException:
        report['status'] = 'failed'
        raise
    finally:
        artifacts.seal(target, report)
    return report


def evaluate(release, build_path, output, store):
    """Only this command reads evaluator judgments. Query strings are isolated."""
    from ai.evaluation.retrieval import aggregate, score
    batch, docs, config, _ = artifacts.build_artifact(build_path)
    m = manifest(release, config['release_manifest_sha256'])
    questions = load(asset(release, m, 'evaluation/queries.json'))
    judgments = load(asset(release, m, 'evaluation/judgments.json'))
    labels = {q['query_id']: q for q in judgments}
    if len(labels) != len(judgments) or {q['query_id'] for q in questions} != set(labels):
        raise ValueError('Query/judgment mismatch')
    target = artifacts.destination(output, release, build_path)
    store.ready(read_only=True)
    verify_loaded(store, batch)
    retriever = GraphRetriever(store, docs, config, digest(Path(build_path)/'manifest.json'))
    results, scores = [], []
    for q in questions:
        # No expected document or label enters the retriever.
        packet = retriever.search_question(q['question'])
        gold = labels[q['query_id']]
        known = {(config['release_id'], d): 1 for d in gold['expected_supporting_documents']}
        known.update({(config['release_id'], d): 0 for d in gold['reviewed_non_answering_documents']})
        hits = [{'snapshot_ref': config['release_id'], 'source_record_id': e['source_record_id']}
                for e in packet['evidence']]
        metric = score(hits, known, config['top_k'])
        scores.append(metric)
        results.append({'query_id': q['query_id'], 'retrieval': packet, 'metrics': metric})
    result = {'status': 'ok', 'query_count': len(results), 'queries': results,
        'metrics': aggregate(scores), 'judgment_status': 'development draft; unjudged is not negative',
        'coverage_limit': 'Explicit identifiers and lexical document-title seeds, followed by bounded graph traversal; no embeddings.'}
    save(target/'evaluation.json', result)
    artifacts.seal(target, {'kind': 'graph-evaluation-v1', 'build_sha256': retriever.build_sha})
    return {'status': 'ok', 'query_count': len(results), 'metrics': result['metrics']}
