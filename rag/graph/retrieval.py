"""Bounded, deterministic graph retrieval -> contract-shaped evidence. No model-written queries."""
import ipaddress
import time
import re
from datetime import datetime, timedelta, timezone

from rag.vector.data import identity

from .etl import scope_for
from .validate import node_uid

SOURCE_MAP = {'mitre_attack': 'mitre_attack', 'cve': 'cve', 'cwe': 'cwe', 'playbook': 'playbook',
              'detection_rule': 'detection_rule', 'soc_log': 'soc_log', 'threat_intel': 'threat_intel',
              'kev': 'threat_intel', 'synthetic': 'graph'}
IOC_TYPES = {'domain': 'domain', 'hash': None}
HASH_BY_LENGTH = {32: 'md5', 40: 'sha1', 64: 'sha256'}
STOP = set('the and for from with this that then into its are was were has have had not no '
           'synthetic scenario recorded records record reports reported supplied shows between '
           'before after during same source originating event review against installed '
           'what which how does can explain at on of to as an is'.split())


def reference_terms(text):
    """Lexical entry points from observed wording, not a technique classifier."""
    sentence = re.sub(r'^Synthetic(?: vulnerability-review)? scenario\.\s*', '', text, flags=re.I)
    sentence = re.split(r'(?<=\.)\s+(?=[A-Z])', sentence)[0]
    return list(dict.fromkeys(w for w in re.findall(r'\b[a-z][a-z0-9]{2,39}\b', sentence.lower())
                              if w not in STOP))[:32]


def anchors(incident, config):
    scope = scope_for(incident, config)
    out = {'alert': node_uid('Alert', {'incident_id': incident['incident_id']}),
           'Host': [], 'User': [], 'IPAddress': [], 'pairs': []}
    for e in incident['entities']:
        t, v = e['type'], e['value']
        if t == 'host':
            out['Host'].append(node_uid('Host', {'name': v, 'scope': scope}))
        elif t == 'user':
            out['User'].append(node_uid('User', {'username': v, 'scope': scope}))
        elif t == 'ip':
            ip = ipaddress.ip_address(v)
            out['IPAddress'].append(node_uid('IPAddress', {'address': str(ip), 'scope': scope, 'version': ip.version}))
            out['pairs'].append({'type': 'ipv%d' % ip.version, 'value': str(ip)})
        elif t == 'domain':
            out['pairs'].append({'type': 'domain', 'value': v.lower().rstrip('.')})
        elif t == 'hash' and len(v) in HASH_BY_LENGTH:
            out['pairs'].append({'type': HASH_BY_LENGTH[len(v)], 'value': v.lower()})
    return out


def reference_uids(text, config):
    """Literal references are retrieval seeds, never proof of an incident mapping."""
    ids = {node_uid('Vulnerability', {'cve_id': value.upper()})
           for value in re.findall(r'\bCVE-[0-9]{4}-[0-9]{4,}\b', text, re.I)}
    ids.update(node_uid('AttackTechnique', {'technique_id': value.upper(), 'attack_domain': config['attack_domain']})
               for value in re.findall(r'\bT[0-9]{4}(?:\.[0-9]{3})?\b', text, re.I))
    ids.update(node_uid('Weakness', {'cwe_id': value.upper()})
               for value in re.findall(r'\bCWE-[0-9]+\b', text, re.I))
    return sorted(ids)[:100]


def excerpt(document, limit):
    text = document['content']
    if len(text) <= limit:
        return text, 0, len(text)
    cut = text.rfind('\n\n', 0, limit)
    end = cut if cut > limit // 2 else limit
    return text[:end], 0, end


class GraphRetriever:
    def __init__(self, store, documents, config, build_sha256):
        self.store, self.documents, self.config, self.build_sha = store, documents, config, build_sha256
        self.limit = config['max_rows_per_query']

    def _read(self, log, name, **params):
        started = time.monotonic()
        rows = self.store.read(name, limit=self.limit, **params)
        log.append({'template': name, 'rows': len(rows), 'seconds': round(time.monotonic() - started, 4)})
        return rows

    def _relations(self, log, name, uids, exclude=None):
        if not uids:
            return []
        extra = {'exclude_uid': exclude} if exclude else {}
        if name.startswith('mentions_'):
            extra.update(since=self.since, until=self.until)
        if name in {'refers_to_ip', 'indicates'}:
            extra['until'] = self.until
        return self._read(log, name, anchor_uids=sorted(set(uids)), **extra)

    def search(self, incident):
        from ai.runtime.contracts import contract_validators
        from .etl import ROOT
        contract_validators(ROOT)['incident'].validate(incident)
        now = datetime.fromisoformat(incident['timestamp'])
        self.until = now.isoformat().replace('+00:00', 'Z')
        self.since = (now-timedelta(seconds=self.config.get('history_window_seconds', 86400))).isoformat().replace('+00:00', 'Z')
        self.store.deadline = time.monotonic()+self.config.get('retrieval_timeout_seconds', 30)
        a, log, hops = anchors(incident, self.config), [], []
        alert = a['alert']
        hops += [(1, r) for r in self._relations(log, 'mapped_to', [alert])]
        hops += [(1, r) for r in self._relations(log, 'has_vulnerability', a['Host'])]
        ip_rel = self._relations(log, 'refers_to_ip', a['IPAddress'])
        hops += [(1, r) for r in ip_rel]
        for name, key in (('mentions_host', 'Host'), ('mentions_user', 'User'), ('mentions_ip', 'IPAddress')):
            hops += [(1, r) for r in self._relations(log, name, a[key], exclude=alert)]
        direct = self._read(log, 'indicator_match', pairs=a['pairs'], until=self.until) if a['pairs'] else []
        indicators = {r['from_props']['uid'] for r in ip_rel} | {r['node_uid'] for r in direct}
        ind_rel = self._relations(log, 'indicates', indicators)
        hops += [(2, r) for r in ind_rel]
        mal_rel = self._relations(log, 'uses', {r['to_props']['uid'] for r in ind_rel})
        hops += [(3, r) for r in mal_rel]
        techniques = {r['to_props']['uid'] for _, r in hops if r['to_label'] == 'AttackTechnique'}
        hops += [(4, r) for r in self._relations(log, 'subtechnique_of', techniques)]
        items = self._evidence(hops, direct, log)
        references = reference_uids(incident['description'], self.config)
        # Only explicit IDs get direct-reference priority. A subject reached
        # from a lexical document is a neighbor, not another direct query seed.
        explicit = list(references)
        terms = reference_terms(incident['description'])
        lexical = self._read(log, 'reference_titles', terms=terms) if terms else []
        if lexical:
            subjects = self._read(log, 'document_subjects', anchor_uids=[r['node_uid'] for r in lexical])
            references = sorted(set(references) | {r['node_uid'] for r in subjects})
        if references or lexical:
            seeds = self._read(log, 'reference_nodes', anchor_uids=explicit) if explicit else []
            extra = []
            def add_reference(hop, source, record_id, snapshot, content, key):
                eid = 'GE-' + identity([key, record_id, snapshot, content])[:40]
                extra.append({'evidence_id': eid, 'source': SOURCE_MAP[source], 'source_record_id': record_id,
                    'snapshot_ref': snapshot, 'content': content, 'score': None, 'score_kind': 'none',
                    'retrieval_method': 'graph', '_hop': hop, '_order': len(items)+len(extra)+1})
            for row in seeds:
                self._document_evidence(add_reference, 1, row['props'], log)
            for row in lexical:
                self._document_evidence(add_reference, 1, row['props'], log)
            for row in (self._read(log, 'reference_documents', anchor_uids=references) if references else []):
                self._document_evidence(add_reference, 2, row['props'], log)
            existing = {e['evidence_id'] for e in items}
            for e in extra:
                if e['evidence_id'] not in existing:
                    items.append(e)
                    existing.add(e['evidence_id'])
        items.sort(key=lambda e: (e['_hop'], e['_order']))
        selected = [{k: v for k, v in e.items() if not k.startswith('_')} for e in items[:self.config['top_k']]]
        return {'incident_id': incident['incident_id'], 'incident_sha256': identity(incident),
                'build_sha256': self.build_sha, 'configuration_sha256': identity(self.config),
                'query_strategy': self.config['query_version'], 'anchors': {k: v for k, v in a.items() if k != 'pairs'},
                'queries': log, 'candidate_total': len(items),
                'candidate_total_scope': 'observed after bounded database queries',
                'query_limit_reached': any(q['rows'] == self.limit for q in log),
                'truncated': len(items) > len(selected),
                'evidence': selected, 'status': 'ok' if selected else 'empty'}

    def search_question(self, question):
        if not isinstance(question, str) or not 0 < len(question) <= 4000:
            raise ValueError('Invalid retrieval question')
        return self.search({'schema_version': '1.0.0', 'incident_id': 'QUERY-'+identity(question)[:24],
            'source_event_id': 'QUERY', 'source': 'graph-question', 'severity': 'informational',
            'timestamp': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
            'description': question, 'entities': [], 'ingestion_kind': 'synthetic'})

    def _evidence(self, hops, direct, log):
        found, order = {}, 0

        def add(hop, source, record_id, snapshot, content, key):
            nonlocal order
            eid = 'GE-' + identity([key, record_id, snapshot, content])[:40]
            if eid not in found:
                order += 1
                found[eid] = {'evidence_id': eid, 'source': SOURCE_MAP[source], 'source_record_id': record_id,
                              'snapshot_ref': snapshot, 'content': content, 'score': None, 'score_kind': 'none',
                              'retrieval_method': 'graph', '_hop': hop, '_order': order}
        seen_docs = {}
        for hop, r in hops:
            s, f, t = r['assertion'], r['from_props'], r['to_props']
            sentence = ('Graph relation %s from %s %s to %s %s, asserted by %s record %s. '
                        'A source assertion is not independent verification.') % (
                r['rel_type'], r['from_label'], label_of(f), r['to_label'], label_of(t), s['source'], s['record_id'])
            add(hop, s['source'], s['source_record_id'], s['snapshot_ref'], sentence, r['relationship_uid'])
            if r['to_label'] in {'AttackTechnique', 'Vulnerability'}:
                seen_docs[t['uid']] = (hop, t)
        for hop, node in seen_docs.values():
            self._document_evidence(add, hop, node, log)
        for r in direct:
            p = r['props']
            for row in self._read(log, 'source_records', anchor_uids=sorted(p['source_record_uids'])):
                s = row['props']
                add(1, s['source'], s['source_record_id'], s['snapshot_ref'],
                    'Exact indicator match: %s %s from provider %s.' % (p['indicator_type'], p['value'], p['provider']),
                    r['node_uid'])
        return list(found.values())

    def _document_evidence(self, add, hop, node, log):
        rows = self._read(log, 'source_records', anchor_uids=sorted(node['source_record_uids']))
        for row in rows:
            s = row['props']
            if s['source'] not in {'mitre_attack', 'cve', 'cwe', 'playbook'}:
                continue
            doc = self.documents.get(s['source_record_id'])
            if doc is None or doc['content_sha256'] != s['content_sha256']:
                raise ValueError('Graph source record does not match the verified document text')
            text, a, b = excerpt(doc, self.config['max_excerpt_chars'])
            add(hop, s['source'], s['source_record_id'], s['snapshot_ref'],
                'Reference document %s, characters %d-%d of %d:\n%s' % (s['source_record_id'], a, b, len(doc['content']), text),
                'document-excerpt')


def label_of(props):
    return (props.get('incident_id') or props.get('technique_id') or props.get('cve_id') or props.get('name')
            or props.get('username') or props.get('address') or props.get('value') or props['uid'])
