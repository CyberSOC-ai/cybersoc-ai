"""CLI fixture routing; actual database behavior is checked by graph_live."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from infrastructure import graph_service as service


class ServiceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(service, 'ROOT', root))

    def test_docker_output_is_forwarded_unless_captured(self):
        with patch.object(service.subprocess, 'run') as run:
            service.docker('version')
            self.assertIs(run.call_args.kwargs['stdout'], service.sys.stdout)
            self.assertIs(run.call_args.kwargs['stderr'], service.sys.stderr)
            service.docker('image', 'inspect', capture=True)
            self.assertTrue(run.call_args.kwargs['capture_output'])
            self.assertNotIn('stdout', run.call_args.kwargs)

    def worker(self, *args):
        with patch.object(service, 'owned', return_value={'State': {'Running': True}}), \
                patch.object(service, 'docker', return_value=SimpleNamespace(stdout='sha256:'+'a'*64, returncode=0)) as docker, \
                patch.object(service.subprocess, 'check_output', side_effect=['b'*40, 'dirty']), \
                patch.object(service.subprocess, 'run', return_value=SimpleNamespace(returncode=0)):
            self.assertEqual(service.main(['test', *args]), 0)
            self.assertTrue((service.ROOT / 'artifacts').is_dir())
            return docker.call_args.args

    def test_explicit_fixture_reaches_live_worker(self):
        command = self.worker('--build', 'artifacts/graph-review/new/fixture-build')
        self.assertIn('GRAPH_LIVE_BUILD=artifacts/graph-review/new/fixture-build', command)
        self.assertIn('GRAPH_LIVE_TESTS=1', command)
        self.assertIn('container:cybersoc-graph-review', command)

    def test_default_ci_fixture_is_preserved(self):
        self.assertIn('GRAPH_LIVE_BUILD=artifacts/graph-live/build', self.worker())

    def test_fixture_escape_and_unknown_options_fail_before_docker(self):
        for args in (['--build', '../outside'], ['--unexpected']):
            with self.subTest(args=args), patch.object(service, 'docker') as docker, self.assertRaises(SystemExit):
                service.main(['test', *args])
            docker.assert_not_called()
