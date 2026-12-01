"""Offline ETL checks against a synthetic release; no Neo4j, no model, no network."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from rag.graph.etl import build_batch, documents_for
from rag.graph import artifacts, pipeline
from rag.graph.validate import validate_batch
from tests.graph.helpers import INCIDENT, make_release


class ETLTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = make_release(self.root / 'release')

    def build(self, **kw):
        return build_batch(self.root / 'release', self.config, **kw)

    def labels(self, batch):
        return sorted(n['label'] for n in batch['nodes'])

    def test_batch_is_valid_deterministic_and_conservative(self):
        batch, report = self.build()
        validate_batch(batch)
        self.assertEqual(json.dumps(batch, sort_keys=True), json.dumps(self.build()[0], sort_keys=True))
        types = {e['type'] for e in batch['relationships']}
        self.assertEqual(types, {'MENTIONS_HOST', 'MENTIONS_USER', 'MENTIONS_IP',
                                 'DESCRIBES_TECHNIQUE', 'DESCRIBES_VULNERABILITY'})
        self.assertNotIn('MAPPED_TO', types)  # Document subjects do not map incidents.
        self.assertEqual(report['incidents']['not_modelled_entities'], {'domain': 1})
        self.assertEqual(report['relationships_by_type']['MENTIONS_IP'], 2)

    def test_knowledge_mapping_and_exclusions_are_reported_not_hidden(self):
        batch, report = self.build()
        techniques = {n['properties']['technique_id']: n['properties']['name']
                      for n in batch['nodes'] if n['label'] == 'AttackTechnique'}
        self.assertEqual(techniques, {'T1098': 'Account Manipulation', 'T1110.001': 'Brute Force: Password Guessing'})
        self.assertEqual([n['properties']['cve_id'] for n in batch['nodes'] if n['label'] == 'Vulnerability'],
                         ['CVE-2025-26465'])
        reasons = {e['document_id']: e['reason'] for e in report['knowledge']['excluded']}
        self.assertEqual(reasons, {'DOC-CWE-0001': 'cwe_identity_unverified'})
        self.assertEqual(report['knowledge']['mapped']['DOC-FIM'], 'Document')
        # Knowledge has document provenance, without inventing an incident mapping.
        self.assertFalse(any(e['type'] in {'MAPPED_TO', 'HAS_VULNERABILITY'} for e in batch['relationships']))

    def test_per_incident_scope_prevents_cross_scenario_merges(self):
        other = {**deepcopy(INCIDENT), 'incident_id': 'B0-LNX-ACCOUNT-001', 'source_event_id': 'E2'}
        config = make_release(self.root / 'two', incidents=(INCIDENT, other))
        batch, _ = build_batch(self.root / 'two', config)
        hosts = [n for n in batch['nodes'] if n['label'] == 'Host']
        self.assertEqual(len(hosts), 2)
        shared = {**config, 'scope_policy': 'release-environment-v1', 'environment_id': 'synthetic-shared-development'}
        self.assertEqual(len([n for n in build_batch(self.root / 'two', shared)[0]['nodes'] if n['label'] == 'Host']), 1)

    def test_unverifiable_identity_is_quarantined(self):
        docs = [('DOC-ATTACK-T9999', 'Wrong', 'https://attack.mitre.org/techniques/T9999/', 'No id in text.'),
                ('DOC-CVE-2025-00001', 'Other', 'https://example.invalid', 'mentions nothing')]
        config = make_release(self.root / 'bad', docs=docs)
        batch, report = build_batch(self.root / 'bad', config)
        self.assertEqual(sorted(e['reason'] for e in report['knowledge']['excluded']),
                         ['cve_identity_unverified', 'technique_id_absent_from_record_text'])
        self.assertFalse([n for n in batch['nodes'] if n['label'] in {'AttackTechnique', 'Vulnerability'}])

    def test_tampered_release_is_rejected_by_shared_verification(self):
        (self.root / 'release/knowledge/text/DOC-FIM.txt').write_text('changed')
        with self.assertRaises(ValueError):
            self.build()

    def test_detector_mapping_requires_matching_alert_and_known_technique(self):
        raw = json.dumps({'id': 'B0-LNX-SSH-001-EVENT', 'rule': {'id': '5760', 'mitre': {'id': ['T1110.001', 'T1021.004']}}})
        batch, report = self.build(raw_alerts={'B0-LNX-SSH-001': raw.encode()})
        edges = [e for e in batch['relationships'] if e['type'] == 'MAPPED_TO']
        self.assertEqual(len(edges), 1)
        self.assertEqual(report['incidents']['detector_unresolved'][0]['technique_id'], 'T1021.004')
        wrong = json.dumps({'id': 'OTHER', 'rule': {'id': '1', 'mitre': {'id': ['T1098']}}})
        with self.assertRaises(ValueError):
            self.build(raw_alerts={'B0-LNX-SSH-001': wrong.encode()})

    def test_written_build_is_sealed_and_never_overwritten(self):
        batch, report = self.build()
        docs = documents_for(self.root / 'release', self.config, batch)
        pipeline.build(self.root / 'release', self.root / 'out', self.config)
        self.assertEqual(artifacts.verify(self.root / 'out')['node_count'], len(batch['nodes']))
        self.assertEqual({d['document_id'] for d in docs}, {'DOC-ATTACK-T1098', 'DOC-PASSWORD-GUESSING',
                                                         'DOC-CVE-2025-26465', 'DOC-CWE-0001', 'DOC-FIM'})
        with self.assertRaises(FileExistsError):
            pipeline.build(self.root / 'release', self.root / 'out', self.config)


if __name__ == '__main__':
    unittest.main()
