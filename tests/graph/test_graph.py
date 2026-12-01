"""Template safety, loader proof, retrieval and evidence-contract checks with an in-memory store."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import unittest

from rag.graph import queries
from rag.graph.etl import Builder, add_incident, add_knowledge, configuration, new_report
from rag.graph.load import flat_edge, flat_node, load_batch, verify_loaded
from rag.graph.retrieval import GraphRetriever, anchors
from rag.graph.store import Store, check_params
from rag.graph.validate import ONTOLOGY, validate_batch
from ai.runtime.contracts import contract_validators
from tests.graph.helpers import INCIDENT

ROOT = Path(__file__).resolve().parents[2]
CONFIG = configuration()


def record(did, source, title, url, content):
    return {'document_id': did, 'source': source, 'title': title, 'source_url': url, 'content': content,
            'content_sha256': sha256(content.encode('utf-8')).hexdigest(), 'snapshot_sha256': 'a' * 64}


def make_batch():
    b, report = Builder(), new_report(CONFIG)
    doc = record('DOC-PASSWORD-GUESSING', 'mitre_attack', 'Brute Force: Password Guessing, Sub-technique T1110.001 - Enterprise',
                 'https://attack.mitre.org/techniques/T1110/001/', 'ID: T1110.001. Adversaries may guess passwords.')
    add_knowledge(b, [doc], 'shared-dev-v1', CONFIG, report)
    alert, sid = add_incident(b, INCIDENT, 'shared-dev-v1', 'b' * 64, CONFIG, report)
    technique = next(u for u, n in b.nodes.items() if n['label'] == 'AttackTechnique')
    rule = b.source('detection_rule', 'wazuh-rule:5760', '5760', 'wazuh-alert:sha256:' + 'c' * 64, 'c' * 64)
    b.edge('MAPPED_TO', alert, technique, rule)
    # Synthetic threat-intel chain: indicator -> ip, indicator -> malware -> technique.
    ti = b.source('threat_intel', 'feed:1', 'feed:1', 'feed-snapshot:sha256:' + 'd' * 64, 'd' * 64)
    ip = next(u for u, n in b.nodes.items() if n['label'] == 'IPAddress' and n['properties']['address'] == '198.51.100.24')
    ind = b.node('ThreatIndicator', {'provider': 'feed', 'provider_id': 'i1', 'indicator_type': 'ipv4',
                                     'value': '198.51.100.24'}, ti)
    mal = b.node('Malware', {'name': 'ExampleMal', 'provider': 'feed', 'provider_id': 'm1'}, ti)
    b.edge('REFERS_TO_IP', ind, ip, ti)
    b.edge('INDICATES', ind, mal, ti)
    b.edge('USES', mal, technique, ti)
    return validate_batch(b.batch(CONFIG)), {'DOC-PASSWORD-GUESSING': doc}


class MemoryStore:
    """Executes each named template's semantics in Python; Cypher itself needs a real server."""

    def __init__(self, batch, drop=None):
        self.nodes = {n['uid']: deepcopy(n) for n in batch['nodes']}
        self.edges = deepcopy(batch['relationships'])
        self.calls = []

    def ready(self, *, read_only=False):
        pass  # Unit double only; live read-only enforcement is tested separately.

    def read(self, name, **params):
        check_params(params, 1000)
        self.calls.append(name)
        limit, ids = params['limit'], set(params.get('anchor_uids', []))
        if name in {'count_nodes', 'count_relationships'}:
            return [{'total': len(self.nodes) if name == 'count_nodes' else len(self.edges)}]
        if name == 'inventory_nodes':
            return [{'uid': u, 'labels': [n['label']], 'props': flat_node(n)['properties']}
                    for u, n in sorted(self.nodes.items()) if u > params.get('after_uid', '')][:limit]
        if name == 'inventory_relationships':
            return [{'uid': e['uid'], 'rel_type': e['type'], 'from_uid': e['from_uid'], 'to_uid': e['to_uid'],
                     'props': flat_edge(e)['properties']} for e in sorted(self.edges, key=lambda e: e['uid'])
                    if e['uid'] > params.get('after_uid', '')][:limit]
        if name == 'reference_nodes':
            return [{'node_uid': u, 'props': flat_node(n)['properties']}
                    for u, n in sorted(self.nodes.items()) if u in ids
                    and n['label'] in {'AttackTechnique', 'Vulnerability', 'Weakness'}][:limit]
        if name == 'reference_titles':
            rows = [{'node_uid':u, 'props':flat_node(n)['properties'],
                     'matches':sum(t in n['properties']['title'].lower() for t in params['terms'])}
                    for u,n in self.nodes.items() if n['label']=='Document']
            return sorted((r for r in rows if r['matches']),
                          key=lambda r:(-r['matches'],r['props']['document_id']))[:limit]
        if name == 'document_subjects':
            targets = {e['to_uid'] for e in self.edges if e['from_uid'] in ids
                       and e['type'].startswith(('DESCRIBES_', 'REFERENCES_'))}
            return [{'node_uid':u, 'props':flat_node(n)['properties']}
                    for u,n in sorted(self.nodes.items()) if u in targets][:limit]
        if name == 'reference_documents':
            docs = {e['from_uid'] for e in self.edges if e['to_uid'] in ids
                    and e['type'].startswith(('DESCRIBES_', 'REFERENCES_'))}
            return [{'node_uid': u, 'props': flat_node(n)['properties']}
                    for u, n in sorted(self.nodes.items()) if u in docs][:limit]
        if name == 'source_records':
            return [{'node_uid': u, 'props': self.nodes[u]['properties']} for u in sorted(ids) if u in self.nodes][:limit]
        if name == 'indicator_match':
            pairs = {(p['type'], p['value']) for p in params['pairs']}
            return [{'node_uid': u, 'props': {'uid': u, **n['properties'], 'source_record_uids': n['source_record_uids']}}
                    for u, n in sorted(self.nodes.items()) if n['label'] == 'ThreatIndicator'
                    and (n['properties']['indicator_type'], n['properties']['value']) in pairs][:limit]
        t = {k.lower(): k for k in ONTOLOGY['relationship_types']}[name]
        anchor_to = name in {'refers_to_ip', 'mentions_host', 'mentions_user', 'mentions_ip'}
        rows = []
        for e in sorted(self.edges, key=lambda e: e['uid']):
            a, b = self.nodes[e['from_uid']], self.nodes[e['to_uid']]
            if e['type'] != t or (b if anchor_to else a)['uid'] not in ids or a['uid'] == params.get('exclude_uid'):
                continue
            rows.append({'relationship_uid': e['uid'], 'rel_type': t, 'from_label': a['label'],
                         'from_props': flat_node(a)['properties'], 'to_label': b['label'],
                         'to_props': flat_node(b)['properties'],
                         'assertion': self.nodes[e['source_record_uid']]['properties']})
        return rows[:limit]

    def write(self, query, rows):
        raise AssertionError('Retrieval must never write')


class FakeWriter(MemoryStore):
    def __init__(self):
        super().__init__({'nodes': [], 'relationships': []})
        self.statements = []

    def write(self, query, rows):
        self.statements.append((query, rows))


class TemplateTests(unittest.TestCase):
    def test_read_templates_are_literal_bounded_and_read_only(self):
        for name, text in queries.READ.items():
            with self.subTest(name=name):
                self.assertIs(type(text), str)
                queries.assert_read_only(text)
        for bad in ('MATCH (n) SET n.x = 1 LIMIT $limit', 'MATCH (n) RETURN n', 'CALL db.labels() LIMIT $limit'):
            with self.assertRaises(ValueError):
                queries.assert_read_only(bad)

    def test_write_templates_cover_the_ontology_exactly(self):
        self.assertEqual(set(queries.WRITE_NODES), set(ONTOLOGY['node_types']))
        self.assertEqual(set(queries.WRITE_RELATIONSHIPS), set(ONTOLOGY['relationship_types']))
        for kind, (f, t, text) in queries.WRITE_RELATIONSHIPS.items():
            rule = ONTOLOGY['relationship_types'][kind]
            self.assertEqual(([f], [t]), (rule['from'], rule['to']))
            self.assertIn('[r:%s ' % kind, text)

    def test_parameters_are_validated(self):
        for bad in ({'limit': 0}, {'limit': 5, 'query': 'x'}, {'limit': 5, 'anchor_uids': ['bad']},
                    {'limit': 5, 'pairs': [{'type': 'url', 'value': 'x'}]}):
            with self.assertRaises(ValueError):
                check_params(bad, 50)

    def test_store_rejects_unknown_templates_and_remote_endpoints(self):
        class Driver:
            pass
        with self.assertRaises(ValueError):
            Store('bolt://203.0.113.5:7687', 'u', 'p', driver=Driver())
        s = Store('bolt://127.0.0.1:7687', 'u', 'p', driver=Driver())
        with self.assertRaises(KeyError):
            s.read('MATCH (n) DETACH DELETE n', limit=1)
        with self.assertRaises(ValueError):
            s.write('MATCH (n) DETACH DELETE n', [])


class LoaderTests(unittest.TestCase):
    def test_load_is_ordered_and_verification_detects_tampering(self):
        batch, _ = make_batch()
        w = FakeWriter()
        load_batch(w, batch)
        self.assertTrue(all(q.startswith('CREATE') for q, _ in w.statements[:10]))
        self.assertEqual(sum(len(r) for q, r in w.statements if q.startswith('UNWIND') and 'MERGE (n:' in q), len(batch['nodes']))
        store = MemoryStore(batch)
        self.assertEqual(verify_loaded(store, batch)['relationships'], len(batch['relationships']))
        store.nodes[batch['nodes'][0]['uid']]['properties'] = {**batch['nodes'][0]['properties'], 'x': 'y'}
        with self.assertRaisesRegex(ValueError, 'content differs'):
            verify_loaded(store, batch)
        store.edges = store.edges[1:]
        with self.assertRaises(ValueError):
            verify_loaded(store, batch)

    def test_non_empty_database_is_refused(self):
        batch, _ = make_batch()
        with self.assertRaisesRegex(ValueError, 'not empty'):
            load_batch(MemoryStore(batch), batch)


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.batch, self.docs = make_batch()
        self.store = MemoryStore(self.batch)
        self.retriever = GraphRetriever(self.store, self.docs, CONFIG, 'e' * 64)

    def test_multi_hop_evidence_is_contract_valid_traceable_and_deterministic(self):
        packet = self.retriever.search(INCIDENT)
        self.assertEqual(packet['status'], 'ok')
        repeated = GraphRetriever(MemoryStore(self.batch), self.docs, CONFIG, 'e' * 64).search(INCIDENT)
        # Query duration is measured, not a deterministic retrieval output.
        def without_timings(value):
            return {**value, 'queries': [{k:v for k,v in q.items() if k != 'seconds'} for q in value['queries']]}
        self.assertEqual(without_timings(packet), without_timings(repeated))
        response = {'schema_version': '1.0.0', 'request_id': 'REQ-1', 'trace_id': 'TRC-1', 'status': 'ok',
                    'evidence': packet['evidence']}
        contract_validators(ROOT)['retrieval-response'].validate(response)
        text = ' '.join(e['content'] for e in packet['evidence'])
        self.assertIn('MAPPED_TO', text)
        self.assertTrue(all(e['retrieval_method'] == 'graph' and e['score'] is None for e in packet['evidence']))
        self.assertLessEqual(len(packet['evidence']), CONFIG['top_k'])
        self.assertNotIn('write', ' '.join(self.store.calls))

    def test_threat_intel_chain_is_traversed_through_every_hop(self):
        packet = self.retriever.search(INCIDENT)
        self.assertTrue({'refers_to_ip', 'indicates', 'uses'} <= set(self.store.calls))
        self.assertGreaterEqual(packet['candidate_total'], 4)

    def test_no_link_means_empty_not_invented(self):
        batch, docs = make_batch()
        batch = {**batch, 'nodes': [n for n in batch['nodes'] if n['label'] != 'ThreatIndicator'],
                 'relationships': [e for e in batch['relationships'] if e['type'].startswith('MENTIONS')]}
        packet = GraphRetriever(MemoryStore(batch), docs, CONFIG, 'e' * 64).search(INCIDENT)
        self.assertEqual((packet['status'], packet['evidence']), ('empty', []))

    def test_document_text_must_match_graph_provenance(self):
        docs = {'DOC-PASSWORD-GUESSING': {**self.docs['DOC-PASSWORD-GUESSING'], 'content_sha256': 'f' * 64}}
        with self.assertRaisesRegex(ValueError, 'does not match'):
            GraphRetriever(self.store, docs, CONFIG, 'e' * 64).search(INCIDENT)

    def test_anchors_are_identity_based_and_scope_bound(self):
        a = anchors(INCIDENT, CONFIG)
        other = anchors({**INCIDENT, 'incident_id': 'B0-OTHER'}, CONFIG)
        self.assertTrue(set(a['Host']).isdisjoint(other['Host']))
        self.assertIn({'type': 'domain', 'value': 'example.invalid'}, a['pairs'])


if __name__ == '__main__':
    unittest.main()
