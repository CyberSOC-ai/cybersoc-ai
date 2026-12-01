"""Verified source release -> deterministic graph batch plus an honest coverage report.

Only observed facts and explicit upstream identifiers become nodes/edges. Nothing is
inferred from co-occurrence, alert text or evaluator labels (ontology v1 rules).
"""
from collections import Counter
import ipaddress
import re
from hashlib import sha256
from pathlib import Path

from rag.vector.data import corpus, incidents, load, manifest

from .validate import node_uid, relationship_uid, validate_batch

ROOT = Path(__file__).resolve().parents[2]
CONFIG = Path(__file__).with_name('config.json')
SCOPES = {'per-incident-source-local-v1', 'release-environment-v1'}
TITLE = re.compile(r'^(?P<name>.+?),\s*(?:Sub-)?[Tt]echnique\s+T\d{4}(?:\.\d{3})?\b')


def configuration(path=CONFIG):
    c = load(path)
    for key, low, high in (
            ('top_k', 1, 20), ('max_rows_per_query', 1, 1000),
            ('maximum_documents', 1, 10000), ('maximum_nodes', 1, 100000),
            ('maximum_relationships', 1, 200000), ('generation_input_limit', 1, 3072),
            ('max_excerpt_chars', 128, 14000), ('history_window_seconds', 1, 2592000)):
        if type(c.get(key)) is not int or not low <= c[key] <= high:
            raise ValueError('Invalid graph integer bound: '+key)
    if c['scope_policy'] == 'release-environment-v1' and not re.fullmatch(
            r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', c.get('environment_id', '')):
        raise ValueError('Shared scope requires an explicit environment identity')
    if (c['scope_policy'] not in SCOPES or c['attack_domain'] not in {'enterprise', 'mobile', 'ics'}
            or not 1 <= c['top_k'] <= 20 or not 0 < c['query_timeout_seconds'] <= 60
            or not 0 < c['max_rows_per_query'] <= 1000
            or not 1 <= c.get('retrieval_timeout_seconds', 30) <= 300
            or not 1 <= c.get('history_window_seconds', 86400) <= 2592000
            or not 128 <= c['max_excerpt_chars'] <= 14000
            or not 1 <= c['generation_input_limit'] <= 3072):
        raise ValueError('Invalid graph configuration')
    return c


def scope_for(incident, config):
    if config['scope_policy'] == 'per-incident-source-local-v1':
        return config['release_id'] + ':' + incident['incident_id']
    # A shared scope is a statement that all incidents describe one environment.
    return config['release_id'] + ':' + config['environment_id']


class Builder:
    """Merge on uid; union provenance; quarantine conflicts instead of overwriting."""

    def __init__(self):
        self.nodes, self.edges, self.conflicts = {}, {}, []

    def source(self, source, record_id, source_record_id, snapshot_ref, content_sha256):
        props = {'record_id': record_id, 'source': source, 'source_record_id': source_record_id,
                 'snapshot_ref': snapshot_ref, 'content_sha256': content_sha256}
        uid = node_uid('SourceRecord', props)
        self.nodes.setdefault(uid, {'uid': uid, 'label': 'SourceRecord', 'properties': props})
        return uid

    def node(self, label, props, source_uid):
        uid = node_uid(label, props)
        have = self.nodes.get(uid)
        if have is None:
            self.nodes[uid] = {'uid': uid, 'label': label, 'properties': props,
                               'source_record_uids': [source_uid]}
        elif have['properties'] != props:
            self.conflicts.append({'uid': uid, 'label': label, 'reason': 'conflicting_properties'})
        elif source_uid not in have['source_record_uids']:
            have['source_record_uids'] = sorted({*have['source_record_uids'], source_uid})
        return uid

    def edge(self, kind, start, end, source_uid, props=None):
        uid = relationship_uid(kind, start, end, source_uid)
        self.edges.setdefault(uid, {'uid': uid, 'type': kind, 'from_uid': start, 'to_uid': end,
                                    'source_record_uid': source_uid, 'properties': props or {}})
        return uid

    def batch(self, config):
        nodes = sorted(self.nodes.values(), key=lambda n: (n['label'], n['uid']))
        edges = sorted(self.edges.values(), key=lambda e: e['uid'])
        if len(nodes) > config['maximum_nodes'] or len(edges) > config['maximum_relationships']:
            raise ValueError('Graph batch exceeds configured limits')
        return {'schema_version': '1.0.0', 'ontology_version': config['ontology_version'],
                'nodes': nodes, 'relationships': edges}


def canonical_ip(value):
    return str(ipaddress.ip_address(value))


def technique_from(record, config):
    m = re.fullmatch(config['attack_url_pattern'], record['source_url'])
    if not m:
        return None, 'attack_url_unrecognized'
    tid = m[1] + ('.' + m[2] if m[2] else '')
    if tid not in record['title'] and tid not in record['content']:
        return None, 'technique_id_absent_from_record_text'
    t = TITLE.match(record['title'])
    return {'technique_id': tid, 'name': (t['name'] if t else record['title']).strip(),
            'attack_domain': config['attack_domain'], 'name_fallback': t is None}, None


def add_knowledge(b, records, release_id, config, report):
    excluded = report['knowledge']['excluded']
    documents = []
    for r in records:
        did, src = r['document_id'], r['source']

        def sid():
            return b.source(src, did, did, release_id + ':sha256:' + r['snapshot_sha256'], r['content_sha256'])
        source_uid = sid()
        document = b.node('Document', {'document_id': did, 'title': r['title'], 'source_url': r['source_url'],
            'snapshot_ref': release_id + ':sha256:' + r['snapshot_sha256']}, source_uid)
        documents.append((document, r, source_uid))
        if src == 'mitre_attack':
            info, why = technique_from(r, config)
            if why:
                excluded.append({'document_id': did, 'source': src, 'reason': why})
                continue
            report['knowledge']['name_fallbacks'] += info.pop('name_fallback')
            subject = b.node('AttackTechnique', info, source_uid)
            b.edge('DESCRIBES_TECHNIQUE', document, subject, source_uid)
            report['knowledge']['mapped'][did] = 'AttackTechnique'
        elif src == 'cve':
            m = re.fullmatch(r'DOC-CVE-([0-9]{4}-[0-9]{4,})', did)
            if not m or 'CVE-' + m[1] not in r['title'] + r['content']:
                excluded.append({'document_id': did, 'source': src, 'reason': 'cve_identity_unverified'})
                continue
            subject = b.node('Vulnerability', {'cve_id': 'CVE-' + m[1]}, source_uid)
            b.edge('DESCRIBES_VULNERABILITY', document, subject, source_uid)
            report['knowledge']['mapped'][did] = 'Vulnerability'
        elif src == 'cwe':
            match = re.fullmatch(r'DOC-(CWE-[0-9]+)', did)
            if match and match[1] in r['title'] + r['content']:
                subject = b.node('Weakness', {'cwe_id': match[1]}, source_uid)
                b.edge('DESCRIBES_WEAKNESS', document, subject, source_uid)
                report['knowledge']['mapped'][did] = 'Weakness'
            else:
                excluded.append({'document_id': did, 'source': src, 'reason': 'cwe_identity_unverified'})
        else:
            report['knowledge']['mapped'][did] = 'Document'
    # Document mentions do not assert exploitation, affectedness or actor identity.
    for document, r, source_uid in documents:
        for label, field, pattern, relation in (
                ('AttackTechnique', 'technique_id', r'\bT[0-9]{4}(?:\.[0-9]{3})?\b', 'REFERENCES_TECHNIQUE'),
                ('Vulnerability', 'cve_id', r'\bCVE-[0-9]{4}-[0-9]{4,}\b', 'REFERENCES_VULNERABILITY'),
                ('Weakness', 'cwe_id', r'\bCWE-[0-9]+\b', 'REFERENCES_WEAKNESS')):
            identifiers = set(re.findall(pattern, r['content']))
            for uid, n in list(b.nodes.items()):
                if n['label'] == label and n['properties'][field] in identifiers:
                    describes = relation.replace('REFERENCES_', 'DESCRIBES_')
                    if not any(e['from_uid'] == document and e['to_uid'] == uid and e['type'] == describes
                               for e in b.edges.values()):
                        b.edge(relation, document, uid, source_uid)


def add_incident(b, incident, release_id, asset_sha, config, report):
    sid = b.source('synthetic' if incident['ingestion_kind'] == 'synthetic' else 'soc_log',
                   'incidents/inputs/' + incident['incident_id'] + '.json', incident['incident_id'],
                   release_id + ':sha256:' + asset_sha, asset_sha)
    alert = b.node('Alert', {k: incident[k] for k in ('incident_id', 'timestamp', 'source', 'source_event_id',
                                                       'severity', 'ingestion_kind')}, sid)
    scope = scope_for(incident, config)
    for e in incident['entities']:
        kind, value = e['type'], e['value']
        try:
            if kind == 'host':
                b.edge('MENTIONS_HOST', alert, b.node('Host', {'name': value, 'scope': scope}, sid), sid)
            elif kind == 'user':
                b.edge('MENTIONS_USER', alert, b.node('User', {'username': value, 'scope': scope}, sid), sid)
            elif kind == 'ip':
                ip = ipaddress.ip_address(value)
                b.edge('MENTIONS_IP', alert, b.node('IPAddress', {'address': str(ip), 'scope': scope,
                                                                  'version': ip.version}, sid), sid)
            else:
                report['incidents']['not_modelled_entities'][kind] += 1
                continue
            report['incidents']['modelled_entities'][kind] += 1
        except ValueError:
            report['incidents']['rejected_entities'].append({'incident_id': incident['incident_id'], 'type': kind})
    return alert, sid


def add_detector_mapping(b, incident, alert_uid, raw_alert, config, report):
    """Wazuh rule.mitre.id is an explicit detector assertion; unknown techniques are quarantined."""
    from ai.runtime.contracts import strict_json
    alert = strict_json(raw_alert.decode('utf-8'))
    alert = alert.get('_source', alert)
    if alert.get('id') != incident['source_event_id']:
        raise ValueError('Raw alert does not belong to the incident')
    rule = alert['rule']
    sid = b.source('detection_rule', 'wazuh-rule:' + str(rule['id']), str(rule['id']),
                   'wazuh-alert:sha256:' + sha256(raw_alert).hexdigest(), sha256(raw_alert).hexdigest())
    known = {n['properties']['technique_id']: u for u, n in b.nodes.items() if n['label'] == 'AttackTechnique'}
    for tid in (rule.get('mitre') or {}).get('id', []):
        if tid in known:
            b.edge('MAPPED_TO', alert_uid, known[tid], sid)
            report['incidents']['detector_mapped'] += 1
        else:
            report['incidents']['detector_unresolved'].append({'incident_id': incident['incident_id'], 'technique_id': tid})


def new_report(config):
    return {'release_id': config['release_id'], 'release_manifest_sha256': config['release_manifest_sha256'],
            'scope_policy': config['scope_policy'],
            'knowledge': {'mapped': {}, 'excluded': [], 'name_fallbacks': 0},
            'incidents': {'modelled_entities': Counter(), 'not_modelled_entities': Counter(),
                          'rejected_entities': [], 'detector_mapped': 0, 'detector_unresolved': []}}


def finish(report, batch, b):
    degree = Counter()
    for e in batch['relationships']:
        degree[e['from_uid']] += 1
        degree[e['to_uid']] += 1
    business = [n for n in batch['nodes'] if n['label'] != 'SourceRecord']
    report['nodes_by_label'] = dict(Counter(n['label'] for n in batch['nodes']))
    report['relationships_by_type'] = dict(Counter(e['type'] for e in batch['relationships']))
    report['isolated_nodes'] = sorted(n['properties'].get('technique_id') or n['properties'].get('cve_id')
                                      or n['uid'] for n in business
                                      if n['label'] in {'AttackTechnique', 'Vulnerability'} and not degree[n['uid']])
    report['conflicts'] = b.conflicts
    for k in ('modelled_entities', 'not_modelled_entities'):
        report['incidents'][k] = dict(report['incidents'][k])
    return report


def build_batch(release, config, raw_alerts=None):
    """raw_alerts: optional {incident_id: raw Wazuh alert bytes} for explicit detector mappings."""
    m = manifest(release, config['release_manifest_sha256'])
    records = corpus(release, config)
    inputs, _ = incidents(release, config)
    sha = {a['path']: a['sha256'] for a in m['assets']}
    b, report = Builder(), new_report(config)
    add_knowledge(b, records, config['release_id'], config, report)
    for incident in inputs:
        path = 'incidents/inputs/' + incident['incident_id'] + '.json'
        alert, _ = add_incident(b, incident, config['release_id'], sha[path], config, report)
        if raw_alerts and incident['incident_id'] in raw_alerts:
            add_detector_mapping(b, incident, alert, raw_alerts[incident['incident_id']], config, report)
    # An optional, explicitly declared projection is supplied by reviewed source
    # adapters (e.g. IOC, inventory, ATT&CK STIX). It cannot read evaluator files.
    supplement = next((a for a in m['assets'] if a['path'] == 'knowledge/graph-batch.json'), None)
    if supplement:
        from rag.vector.data import asset
        extra = validate_batch(load(asset(release, m, supplement['path'])))
        source_hashes = {a['sha256'] for a in m['assets'] if a['path'].startswith('knowledge/')
                         and a['path'] != supplement['path']}
        for n in extra['nodes']:
            if n['label'] == 'Alert':
                raise ValueError('Historical alerts require a separate eligibility-aware source adapter')
            if n['label'] == 'SourceRecord':
                p = n['properties']
                if (p['content_sha256'] not in source_hashes
                        or p['snapshot_ref'] != config['release_id'] + ':sha256:' + p['content_sha256']):
                    raise ValueError('Supplement provenance must resolve to declared knowledge bytes')
            if n['uid'] in b.nodes and n != b.nodes[n['uid']]:
                raise ValueError('Supplement conflicts with source projection')
            b.nodes[n['uid']] = n
        for edge in extra['relationships']:
            b.edges[edge['uid']] = edge
    if b.conflicts:
        raise ValueError('Conflicting entity properties require source adjudication')
    batch = validate_batch(b.batch(config))
    return batch, finish(report, batch, b)


def documents_for(release, config, batch):
    """Verified text of exactly the documents that back graph nodes (for bounded excerpts)."""
    used = {n['properties']['source_record_id'] for n in batch['nodes'] if n['label'] == 'SourceRecord'}
    return [{'document_id': r['document_id'], 'content': r['content'], 'content_sha256': r['content_sha256']}
            for r in corpus(release, config) if r['document_id'] in used]
