"""Graph preparation, verified database loading and incident-bound retrieval."""


from pathlib import Path








from rag.vector.data import digest, identity, incidents, load, save, asset


from . import artifacts


from .etl import build_batch, documents_for


from .load import load_batch, verify_loaded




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
