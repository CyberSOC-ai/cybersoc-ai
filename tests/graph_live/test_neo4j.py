"""Opt-in tests on a real populated, server-enforced read-only Neo4j fixture."""
import os
from pathlib import Path
import time
import unittest

from ai.runtime.contracts import RunnerTimeout, contract_validators
from rag.graph import artifacts
from rag.graph.load import verify_loaded
from rag.graph.retrieval import GraphRetriever
from rag.graph.run import database
from rag.graph.etl import ROOT
from rag.graph.queries import READ
from rag.vector.data import digest, load


@unittest.skipUnless(os.environ.get('GRAPH_LIVE_TESTS') == '1', 'Requires the isolated live Neo4j fixture')
class Neo4jTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = Path(os.environ.get('GRAPH_LIVE_BUILD', 'artifacts/graph-live/build'))
        cls.batch, cls.docs, cls.config, _ = artifacts.build_artifact(cls.path)
        cls.store = database(cls.config)
        cls.store.ready(read_only=True)
        cls.incident = load(cls.path/'inputs.json')[0]

    @classmethod
    def tearDownClass(cls):
        cls.store.close()

    def setUp(self):
        self.store.deadline = None

    def test_database_matches_portable_source_artifact(self):
        counts = verify_loaded(self.store, self.batch)
        self.assertEqual(counts['nodes'], len(self.batch['nodes']))
        self.assertEqual(counts['relationships'], len(self.batch['relationships']))

    def test_all_named_cypher_templates_execute(self):
        params = {'anchor_uids':[n['uid'] for n in self.batch['nodes']], 'exclude_uid':'KG-'+'0'*64,
                  'pairs':[{'type':'ipv4','value':'198.51.100.24'}], 'limit':50, 'after_uid':'',
                  'since':'2020-01-01T00:00:00Z', 'until':'2030-01-01T00:00:00Z'}
        params['terms'] = ['password', 'ssh']
        for name in READ:
            with self.subTest(name=name):
                self.assertIsInstance(self.store.read(name, **params), list)

    def test_multi_hop_retrieval_preserves_evidence_contract(self):
        r = GraphRetriever(self.store, self.docs, self.config, digest(self.path/'manifest.json'))
        packet = r.search(self.incident)
        self.assertTrue(packet['evidence'])
        self.assertTrue({'refers_to_ip','indicates','uses'} <= {q['template'] for q in packet['queries']})
        contract_validators(ROOT)['retrieval-response'].validate({'schema_version':'1.0.0',
            'request_id':'RET-live', 'trace_id':'TRC-live', 'status':'ok','evidence':packet['evidence']})

    def test_server_denies_writes_and_retrieval_enforces_deadline(self):
        self.store.ready(read_only=True)
        self.store.deadline = time.monotonic()-1
        with self.assertRaises(RunnerTimeout):
            self.store.read('inventory_nodes', limit=1, after_uid='')

    def test_history_query_excludes_current_and_out_of_window_alert(self):
        from rag.graph.retrieval import anchors
        a = anchors(self.incident, self.config)
        self.assertEqual(self.store.read('mentions_host', anchor_uids=a['Host'],
            exclude_uid=a['alert'], since='2020-01-01T00:00:00Z',
            until='2030-01-01T00:00:00Z', limit=50), [])
        self.assertEqual(self.store.read('mentions_host', anchor_uids=a['Host'],
            exclude_uid='KG-'+'0'*64, since='2027-01-01T00:00:00Z',
            until='2030-01-01T00:00:00Z', limit=50), [])
        rows = self.store.read('mentions_host', anchor_uids=a['Host'],
            exclude_uid='KG-'+'0'*64, since='2020-01-01T00:00:00Z',
            until='2030-01-01T00:00:00Z', limit=50)
        self.assertEqual(len(rows), 1)


if __name__ == '__main__':
    unittest.main()
