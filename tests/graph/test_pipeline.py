"""Artifact, provenance, explicit-reference and CLI boundaries, without services."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from rag.graph import artifacts, pipeline
from rag.graph.etl import configuration
from rag.graph.retrieval import GraphRetriever
from rag.graph.run import main
from rag.graph.store import Store
from rag.vector.data import digest
from tests.graph.helpers import make_release, INCIDENT
from tests.graph.test_graph import MemoryStore


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = make_release(self.root/'release')
        pipeline.build(self.root/'release', self.root/'build', self.config)

    def test_portable_restore_requires_exact_inventory_and_document_bytes(self):
        artifacts.export_build(self.root/'build', self.root/'restored')
        self.assertEqual(digest(self.root/'build/manifest.json'), digest(self.root/'restored/manifest.json'))
        (self.root/'restored/extra.txt').write_text('unexpected')
        with self.assertRaisesRegex(ValueError, 'inventory'):
            artifacts.build_artifact(self.root/'restored')
        with self.assertRaises(ValueError):
            artifacts.export_build(self.root/'build', self.root/'build')

    def test_explicit_cve_finds_reference_without_asserting_host_affectedness(self):
        batch, docs, config, _ = artifacts.build_artifact(self.root/'build')
        incident = {**deepcopy(INCIDENT), 'description': 'Review CVE-2025-26465; applicability is unknown.'}
        result = GraphRetriever(MemoryStore(batch), docs, config, 'a'*64).search(incident)
        self.assertEqual(result['status'], 'ok')
        self.assertIn('DOC-CVE-2025-26465', {e['source_record_id'] for e in result['evidence']})
        self.assertEqual(sum(e['source_record_id'] == 'DOC-CVE-2025-26465'
                             for e in result['evidence']), 1)
        self.assertFalse(any(e['type'] == 'HAS_VULNERABILITY' for e in batch['relationships']))

    def test_cwe_and_operational_documents_remain_source_traceable(self):
        docs = [('DOC-CWE-390', 'CWE-390', 'https://cwe.mitre.org/data/definitions/390.html', 'CWE-390 description'),
                ('DOC-GUIDE', 'Operational guide', 'https://example.invalid/guide', 'Discusses CWE-390, not a host finding.')]
        config = make_release(self.root/'more', docs=docs)
        pipeline.build(self.root/'more', self.root/'more-build', config)
        batch, refs, config, _ = artifacts.build_artifact(self.root/'more-build')
        packet = GraphRetriever(MemoryStore(batch), refs, config, 'b'*64).search_question('What is CWE-390?')
        self.assertEqual({e['source_record_id'] for e in packet['evidence']}, {'DOC-CWE-390', 'DOC-GUIDE'})
        self.assertTrue(all(e['source'] in {'cwe', 'playbook'} for e in packet['evidence']))

    def test_direct_document_match_precedes_its_graph_neighbors(self):
        docs = [('DOC-CWE-390', 'CWE-390', 'https://cwe.mitre.org/data/definitions/390.html', 'CWE-390 description'),
                ('DOC-GUIDE', 'Operational phoenix guide', 'https://example.invalid/guide', 'Discusses CWE-390.')]
        config = make_release(self.root/'ranked', docs=docs)
        pipeline.build(self.root/'ranked', self.root/'ranked-build', config)
        batch, refs, config, _ = artifacts.build_artifact(self.root/'ranked-build')
        retriever = GraphRetriever(MemoryStore(batch), refs, config, 'b'*64)
        packet = retriever.search_question('Explain the phoenix guide')
        self.assertEqual(packet['evidence'][0]['source_record_id'], 'DOC-GUIDE')
        explicit = retriever.search_question('Explain CWE-390 with the phoenix guide')
        self.assertEqual(explicit['evidence'][0]['source_record_id'], 'DOC-CWE-390')

    def test_reference_hash_is_checked_even_after_resealing_artifact(self):
        path = self.root/'build/documents.json'
        docs = json.loads(path.read_text())
        docs[0]['content'] += ' tampered'
        path.write_text(json.dumps(docs), encoding='utf-8')
        m = json.loads((self.root/'build/manifest.json').read_text())
        m['files_sha256']['documents.json'] = digest(path)
        (self.root/'build/manifest.json').write_text(json.dumps(m), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'text changed'):
            artifacts.build_artifact(self.root/'build')

    def test_local_hostname_prefix_cannot_admit_remote_hosts_or_credentials(self):
        for uri in ('bolt://localhost.attacker.invalid:7687', 'bolt://127.0.0.1@remote.invalid:7687',
                    'bolt://neo4j.attacker.invalid:7687', 'bolt://localhost:7687/path', 'neo4j://localhost:7687'):
            with self.subTest(uri=uri), self.assertRaises(ValueError):
                Store(uri, 'u', 'p', driver=object())

    def test_resealed_build_cannot_change_bound_inputs_or_configuration(self):
        for name in ('inputs.json', 'configuration.json'):
            with self.subTest(name=name):
                target = self.root/name.replace('.json', '-altered')
                artifacts.export_build(self.root/'build', target)
                data = json.loads((target/name).read_text())
                if name == 'inputs.json':
                    data[0]['description'] = 'Changed incident'
                else:
                    data['top_k'] = 1
                (target/name).write_text(json.dumps(data), encoding='utf-8')
                m = json.loads((target/'manifest.json').read_text())
                m['files_sha256'][name] = digest(target/name)
                (target/'manifest.json').write_text(json.dumps(m), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'identity mismatch'):
                    artifacts.build_artifact(target)

    def test_cli_rejects_missing_paths_before_starting_services(self):
        for argv in (['load'], ['investigate', '--build', 'missing', '--output', 'unused']):
            with self.assertRaises(SystemExit):
                main(argv)

    def test_large_inventory_is_paginated(self):
        from rag.graph.etl import Builder
        from rag.graph.load import verify_loaded
        builder = Builder()
        sid = builder.source('synthetic', 'fixture', 'fixture', 'fixture:1', sha256(b'x').hexdigest())
        for i in range(620):
            builder.node('Host', {'scope': 'test', 'name': 'host-'+str(i)}, sid)
        batch = builder.batch(configuration())
        self.assertEqual(verify_loaded(MemoryStore(batch), batch)['nodes'], 621)

    def test_inventory_counts_detect_records_skipped_by_uid_pagination(self):
        from rag.graph.load import verify_loaded
        batch, _, _, _ = artifacts.build_artifact(self.root/'build')
        class ExtraRecordStore(MemoryStore):
            def read(self, name, **params):
                rows = super().read(name, **params)
                if name == 'count_nodes':
                    rows[0]['total'] += 1  # A null/duplicate UID outside the keyset.
                return rows
        with self.assertRaisesRegex(ValueError, 'record count'):
            verify_loaded(ExtraRecordStore(batch), batch)


if __name__ == '__main__':
    unittest.main()
