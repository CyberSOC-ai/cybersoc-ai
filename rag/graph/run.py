"""Reproducible graph build, load/restore, retrieval, evaluation and generation."""
import argparse
import json
import os
from pathlib import Path

from .etl import CONFIG, ROOT, configuration


def database(config, *, ingest=False):
    from .store import Store, IngestStore
    user = os.environ.get('GRAPH_NEO4J_USER', 'neo4j')
    password_file = os.environ.get('GRAPH_NEO4J_PASSWORD_FILE')
    password = (Path(password_file).read_text(encoding='utf-8').strip() if password_file
                else os.environ.get('GRAPH_NEO4J_PASSWORD'))
    if not password:
        if os.environ.get('GRAPH_ISOLATED_NO_AUTH') != '1':
            raise ValueError('Configure graph credentials or explicit isolated Docker mode')
        user = None
    return (IngestStore if ingest else Store)(os.environ.get('GRAPH_NEO4J_URI', 'bolt://127.0.0.1:7687'),
        user, password, timeout=config['query_timeout_seconds'])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['build', 'load', 'verify', 'export', 'restore',
                                           'retrieve', 'evaluate', 'preflight', 'investigate'])
    parser.add_argument('--config', type=Path)
    parser.add_argument('--release', type=Path, default=ROOT/'datasets/releases/shared-dev-v1')
    parser.add_argument('--build', type=Path)
    parser.add_argument('--packets', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--raw-alerts', type=Path, help='Explicit directory of incident-ID.json Wazuh records')
    parser.add_argument('--incident', type=Path, help='Optional normalized incident outside the build inputs')
    parser.add_argument('--case')
    parser.add_argument('--runtime-config', type=Path, help='Trusted deployment override, recorded in freeze.json')
    args = parser.parse_args(argv)
    if args.command != 'verify' and args.output is None:
        parser.error('--output is required and must be a new directory')
    if args.command != 'build' and args.build is None:
        parser.error('--build is required')
    if args.command in {'preflight', 'investigate'} and args.packets is None:
        parser.error('--packets is required')
    from . import artifacts, pipeline
    if args.command == 'build':
        result = pipeline.build(args.release, args.output, configuration(args.config or CONFIG), args.raw_alerts)
    elif args.command == 'export':
        result = artifacts.export_build(args.build, args.output)
    elif args.command in {'preflight', 'investigate'}:
        from .generation import run
        result = run(args.build, args.packets, args.output, runtime_path=args.runtime_config,
                     preflight=args.command == 'preflight', case=args.case)
    else:
        batch, _, config, _ = artifacts.build_artifact(args.build,
            configuration(args.config) if args.config else None)
        store = database(config, ingest=args.command in {'load', 'restore'})
        try:
            if args.command in {'load', 'restore'}:
                result = pipeline.populate(args.build, args.output, store)
            elif args.command == 'verify':
                from .load import verify_loaded
                store.ready(read_only=True)
                result = {'status': 'ok', **verify_loaded(store, batch)}
            elif args.command == 'retrieve':
                result = pipeline.retrieve(args.build, args.output, store, incident_path=args.incident, case=args.case)
            else:
                result = pipeline.evaluate(args.release, args.build, args.output, store)
        finally:
            store.close()
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 1 if result.get('status') in {'failed', 'completed_with_failures', 'source_changed'} else 0


if __name__ == '__main__':
    try:
        status = main()
    except Exception as exc:
        # Never print database credentials, endpoint errors or model output.
        print('Graph command failed: '+type(exc).__name__+'. Inspect inputs and recorded artifacts.')
        status = 2
    raise SystemExit(status)
