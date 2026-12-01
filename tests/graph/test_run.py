"""End-to-end orchestration with a controlled model; not an inference benchmark."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

from ai.runtime.contracts import RunnerUnavailable
from rag.graph import artifacts, pipeline
from rag.graph.generation import run
from tests.graph.helpers import INCIDENT, make_release
from tests.graph.test_graph import MemoryStore


class Client:
    def __init__(self, **kwargs):
        pass

    def _request(self, path, value, deadline):
        yield {'prompt': json.dumps(value)} if path == '/apply-template' else {'tokens': [1]*1000}

    def generate(self, messages, schema, deadline):
        return json.dumps({'summary': 'Reference context does not establish exploitation.',
            'triage_verdict': 'undetermined', 'risk_level': 'medium', 'mitre_techniques': [],
            'recommended_actions': [], 'citation_ids': ['G1']}), {'generated_tokens': 20}


class RunTests(unittest.TestCase):
    def setUp(self):
        # Offline orchestration tests use a synthetic launcher identity. The dev
        # image has no Git; real runs receive host identity from graph_service.
        self.enterContext(patch('ai.runtime.provenance.git_state', return_value=('b'*40, True)))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        incident = {**deepcopy(INCIDENT), 'incident_id': 'NEW-001', 'description': 'Review CVE-2025-26465.'}
        config = make_release(self.root/'release', incidents=[incident])
        pipeline.build(self.root/'release', self.root/'build', config)
        batch, _, _, _ = artifacts.build_artifact(self.root/'build')
        pipeline.retrieve(self.root/'build', self.root/'packets', MemoryStore(batch))

    def run_with(self, folder, **kwargs):
        from rag.graph.etl import ROOT
        runtime = json.loads((ROOT/'ai/runtime/configs/qwen-cpu-linux.json').read_text())
        with patch('ai.runtime.configuration.configuration', return_value=runtime), \
                patch('ai.runtime.lifecycle.LocalRuntime', return_value=MagicMock()), \
                patch('ai.runtime.llama_server.LlamaServer', Client):
            return run(self.root/'build', self.root/'packets', self.root/folder, **kwargs)

    def test_generation_writes_valid_result_trace_and_reproducible_artifact(self):
        result = self.run_with('run')
        self.assertEqual(result['counts'], {'intended':1,'attempted':1,'valid':1,'failed':0,'not_attempted':0})
        self.assertEqual(result['generation_attempts'], 1)
        artifacts.verify(self.root/'run')
        data = json.loads((self.root/'run/NEW-001/result.json').read_text())
        self.assertEqual(data['mode'], 'graph')
        self.assertEqual(data['recommended_actions'], [])
        trace = json.loads((self.root/'run/NEW-001/trace.json').read_text())
        self.assertEqual(trace['mode'], 'graph')
        self.assertEqual([(s['step'], s['component']) for s in trace['steps']],
                         [(1, 'retrieval'), (2, 'inference')])
        self.assertEqual(trace['trace_id'], data['trace_id'])
        self.assertEqual(trace['incident_id'], data['incident_id'])
        for step in trace['steps']:
            for key in ('input_ref', 'output_ref'):
                if key in step:
                    self.assertTrue((self.root/'run'/step[key]).is_file())

    def test_preflight_does_not_generate(self):
        result = self.run_with('preflight', preflight=True)
        self.assertEqual(result['generation_attempts'], 0)
        self.assertFalse((self.root/'preflight/NEW-001/result.json').exists())

    def test_missing_model_is_a_recorded_failure(self):
        with patch('ai.runtime.configuration.configuration', side_effect=RunnerUnavailable('missing')):
            result = run(self.root/'build', self.root/'packets', self.root/'failure')
        self.assertEqual(result['counts']['failed'], 1)
        self.assertEqual(result['generation_attempts'], 0)
        data = json.loads((self.root/'failure/NEW-001/result.json').read_text())
        self.assertEqual(data['error']['code'], 'dependency_unavailable')
        trace = json.loads((self.root/'failure/NEW-001/trace.json').read_text())
        self.assertEqual(trace['mode'], 'graph')
        self.assertEqual([s['component'] for s in trace['steps']], ['retrieval', 'inference'])
        self.assertEqual([s['status'] for s in trace['steps']], ['ok', 'error'])
        artifacts.verify(self.root/'failure')

    def test_changed_packet_is_rejected_before_model_load(self):
        (self.root/'packets/NEW-001.json').write_text('{}')
        with patch('ai.runtime.lifecycle.LocalRuntime') as model, self.assertRaises(ValueError):
            run(self.root/'build', self.root/'packets', self.root/'bad')
        model.assert_not_called()


if __name__ == '__main__':
    unittest.main()
