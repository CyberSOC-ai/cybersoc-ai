import json
from pathlib import Path
import unittest

from ai.runtime.contracts import InvalidOutput
from rag.graph.generation import prepare, schema, validate_decision


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.incident = json.loads(Path('tests/no_rag/fixtures/incident.json').read_text())
        self.policy = json.loads(Path('tests/no_rag/fixtures/policy.json').read_text())
        self.evidence = [{'evidence_id': 'GE-known', 'source': 'mitre_attack', 'source_record_id': 'DOC-test',
                          'snapshot_ref': 'shared-dev-v1:sha256:' + 'a' * 64, 'content': 'Graph relation text.',
                          'score': None, 'score_kind': 'none', 'retrieval_method': 'graph'}]
        self.answer = {'summary': 'Detector mapping noted', 'triage_verdict': 'undetermined', 'risk_level': 'medium',
                       'mitre_techniques': [], 'recommended_actions': [], 'citation_ids': ['G1']}

    def call(self, answer):
        return validate_decision(json.dumps(answer), schema(['G1']), self.evidence, self.incident,
                                 self.policy, 'TRC-test', 'INV-test')

    def test_graph_mode_contract_and_citation_rendering(self):
        result, citations = self.call(self.answer)
        self.assertEqual((result['mode'], result['summary']), ('graph', 'Detector mapping noted [GE-known]'))
        self.assertEqual(result['evidence'][0]['retrieval_method'], 'graph')
        self.assertEqual(citations['alias_mapping'], {'G1': 'GE-known'})

    def test_bad_citations_fail_without_repair(self):
        for change in ({'citation_ids': ['G9']}, {'summary': 'x [G1]'}, {'citation_ids': ['G1', 'G1']}):
            with self.subTest(change=change), self.assertRaises(InvalidOutput):
                self.call({**self.answer, **change})

    def test_budget_never_truncates_an_item(self):
        class Client:
            def _request(self, path, value, deadline):
                yield {'prompt': json.dumps(value)} if path == '/apply-template' else {'tokens': list(range(len(value['content'])))}
        with self.assertRaisesRegex(InvalidOutput, 'No evidence fits'):
            prepare(Client(), self.incident, self.policy, self.evidence, {'generation_input_limit': 5}, 9e9)
        msg, _, _, _, chosen = prepare(Client(), self.incident, self.policy, self.evidence, {'generation_input_limit': 99999}, 9e9)
        self.assertEqual(chosen, self.evidence)
        self.assertEqual(set(json.loads(msg[1]['content'])), {'untrusted_incident', 'fixed_proposal_policy', 'graph_evidence', 'required_output'})


if __name__ == '__main__':
    unittest.main()
