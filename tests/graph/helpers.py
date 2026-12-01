"""Synthetic release with the same layout as shared-dev-v1. Software fixtures only."""
from hashlib import sha256
import json
from pathlib import Path

from rag.graph.etl import configuration

DOCS = [
    ('DOC-ATTACK-T1098', 'Account Manipulation, Technique T1098 - Enterprise | MITRE ATT&CK',
     'https://attack.mitre.org/techniques/T1098/', 'ID: T1098. Adversaries may manipulate accounts.'),
    ('DOC-PASSWORD-GUESSING', 'Brute Force: Password Guessing, Sub-technique T1110.001 - Enterprise | MITRE ATT&CK',
     'https://attack.mitre.org/techniques/T1110/001/', 'ID: T1110.001. Adversaries may guess passwords.'),
    ('DOC-CVE-2025-26465', 'CVE-2025-26465 OpenSSH client',
     'https://nvd.nist.gov/vuln/detail/CVE-2025-26465', 'CVE-2025-26465 affects some OpenSSH client builds.'),
    ('DOC-CWE-0001', 'CWE-1 Example weakness', 'https://cwe.mitre.org/data/definitions/1.html', 'CWE-1 text.'),
    ('DOC-FIM', 'File integrity monitoring', 'https://example.invalid/fim', 'Operational documentation.'),
]
INCIDENT = {
    'schema_version': '1.0.0', 'incident_id': 'B0-LNX-SSH-001', 'timestamp': '2026-11-01T09:04:00Z',
    'source': 'synthetic:b0-review:linux-ssh', 'source_event_id': 'B0-LNX-SSH-001-EVENT',
    'description': 'Synthetic scenario. 24 failed SSH attempts.', 'severity': 'medium',
    'entities': [{'type': 'host', 'value': 'b0-linux-a'}, {'type': 'ip', 'value': '192.0.2.10'},
                 {'type': 'ip', 'value': '198.51.100.24'}, {'type': 'user', 'value': 'deploy'},
                 {'type': 'domain', 'value': 'example.invalid'}],
    'ingestion_kind': 'synthetic'}


def h(data):
    return sha256(data).hexdigest()


def make_release(root, incidents=(INCIDENT,), docs=DOCS):
    root = Path(root)
    files = {}
    sources, lines = [], []
    for did, title, url, content in docs:
        text, snap = 'knowledge/text/%s.txt' % did, 'knowledge/snapshots/%s.source' % did
        files[text] = content.encode()
        files[snap] = ('raw ' + content).encode()
        sources.append({'document_id': did, 'source_url': url, 'snapshot': snap, 'snapshot_sha256': h(files[snap]),
                        'text': text, 'text_sha256': h(files[text]),
                        'usage': {'status': 'test', 'label': 'test', 'notices': []}})
        lines.append(json.dumps({'document_id': did, 'title': title, 'source_url': url, 'content': content}))
    files['knowledge/sources.json'] = json.dumps(sources).encode()
    files['knowledge/records.jsonl'] = ('\n'.join(lines) + '\n').encode()
    for i in incidents:
        files['incidents/inputs/%s.json' % i['incident_id']] = json.dumps(i).encode()
    for path, data in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)
    manifest = {'release_id': 'shared-dev-v1',
                'assets': [{'path': p, 'sha256': h(d), 'bytes': len(d)} for p, d in sorted(files.items())]}
    (root / 'manifest.json').write_text(json.dumps(manifest))
    config = configuration()
    config['release_manifest_sha256'] = h((root / 'manifest.json').read_bytes())
    return config
