"""Portable sealed graph artifacts. No unlisted files, links or path escapes."""
from pathlib import Path
import shutil

from rag.vector.data import digest, identity, load, save
from .validate import validate_batch


def destination(path, *protected):
    target = Path(path).resolve()
    for source in protected:
        if source is not None and target.is_relative_to(Path(source).resolve()):
            raise ValueError('Output cannot modify an input artifact')
    target.mkdir(parents=True, exist_ok=False)
    return target


def seal(path, metadata):
    path = Path(path)
    files = {}
    for p in sorted(path.rglob('*')):
        if p.is_symlink():
            raise ValueError('Symlinked artifact')
        if p.is_file() and p != path/'manifest.json':
            files[p.relative_to(path).as_posix()] = digest(p)
    save(path/'manifest.json', {**metadata, 'files_sha256': files})


def verify(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError('Symlinked artifact')
    m = load(path/'manifest.json')
    actual = {}
    for p in sorted(path.rglob('*')):
        if p.is_symlink():
            raise ValueError('Symlinked artifact')
        if p.is_file() and p != path/'manifest.json':
            actual[p.relative_to(path).as_posix()] = digest(p)
    if actual != m['files_sha256']:
        raise ValueError('Artifact inventory/checksum mismatch')
    return m


def build_artifact(path, config=None):
    path = Path(path)
    m = verify(path)
    if m.get('kind') != 'graph-build-v1':
        raise ValueError('Not a graph build')
    saved = load(path/'configuration.json')
    from .etl import configuration
    configuration(path/'configuration.json')
    if m.get('configuration_sha256') != identity(saved):
        raise ValueError('Build configuration identity mismatch')
    if config is not None and config != saved:
        raise ValueError('Build/configuration mismatch')
    batch = validate_batch(load(path/'graph-batch.json'))
    records = load(path/'documents.json')
    docs = {r['document_id']: r for r in records}
    if len(docs) != len(records):
        raise ValueError('Duplicate reference document identity')
    inputs = load(path/'inputs.json')
    if (len({i['incident_id'] for i in inputs}) != len(inputs)
            or {i['incident_id']: identity(i) for i in inputs} != m['incident_hashes']):
        raise ValueError('Build incident identity mismatch')
    from hashlib import sha256
    for r in docs.values():
        if sha256(r['content'].encode('utf-8')).hexdigest() != r['content_sha256']:
            raise ValueError('Reference document text changed')
    return batch, docs, saved, m


def export_build(source, output):
    build_artifact(source)
    target = destination(output, source)
    for p in Path(source).rglob('*'):
        if p.is_file():
            dest = target/p.relative_to(source)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest)
    build_artifact(target)
    return {'status': 'ok', 'build_sha256': digest(target/'manifest.json')}
