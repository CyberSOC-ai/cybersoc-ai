"""Create an explicitly synthetic live-Cypher fixture, never a benchmark release."""
import sys
from pathlib import Path

from rag.graph import artifacts
from rag.vector.data import identity, save
from tests.graph.test_graph import make_batch, CONFIG
from tests.graph.helpers import INCIDENT


def create(output):
    batch, docs = make_batch()
    target = artifacts.destination(output)
    save(target/'graph-batch.json', batch)
    save(target/'documents.json', list(docs.values()))
    save(target/'configuration.json', CONFIG)
    save(target/'inputs.json', [INCIDENT])
    save(target/'coverage.json', {'synthetic_software_fixture': True, 'quality_claim': False})
    artifacts.seal(target, {'kind': 'graph-build-v1', 'release_id': 'synthetic-live-test',
        'incident_hashes': {INCIDENT['incident_id']: identity(INCIDENT)}, 'incident_assets': [],
        'configuration_sha256': identity(CONFIG)})


if __name__ == '__main__':
    create(Path(sys.argv[1]))
