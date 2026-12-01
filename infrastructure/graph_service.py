"""Local Docker Neo4j lifecycle. Only owns labelled containers; never deletes data volumes.

The local Community profile has no authentication and no network or published port.
Workers share its network namespace and use fixed graph queries. Freeze the database
read-only before retrieval. For deployments with accounts, use the graph CLI directly
with a separately provisioned reader account instead of this isolated profile.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
NEO4J_IMAGE = 'neo4j:5.26.0-community@sha256:5a015e53de1895e7eee1574ae0325cf8c4b89587222778108c594bdd45a474b5'
LABEL = 'cybersoc.graph.local-v1'


def docker(*args, capture=False):
    # Explicit handles preserve Docker output through CREATE_NO_WINDOW when the
    # host command is redirected to a review/CI log on Windows.
    output = {'capture_output': True} if capture else {'stdout': sys.stdout, 'stderr': sys.stderr}
    return subprocess.run(['docker', *map(str, args)], check=True, cwd=ROOT,
                          text=True, **output,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def owned(name):
    result = subprocess.run(['docker', 'container', 'inspect', name], capture_output=True, text=True,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        return None
    info = json.loads(result.stdout)[0]
    if info['Config']['Labels'].get(LABEL) != 'true':
        raise ValueError('Container name belongs to another task')
    return info


def start(name, volume, read_only):
    if owned(name):
        raise ValueError('Container exists; use readonly or stop before restarting')
    docker('run', '-d', '--pull=never', '--name', name, '--label', LABEL+'=true',
        '--network', 'none', '--hostname', 'localhost', '--memory', '1536m', '--memory-swap', '1536m', '--cpus', '2',
        '--user', '7474:7474', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
        '-e', 'NEO4J_AUTH=none', '-e', 'NEO4J_server_http_enabled=false',
        '-e', 'NEO4J_server_memory_heap_initial__size=256m', '-e', 'NEO4J_server_memory_heap_max__size=512m',
        '-e', 'NEO4J_server_memory_pagecache_size=256m',
        '-e', 'NEO4J_server_databases_default__to__read__only='+str(read_only).lower(),
        '--mount', 'type=volume,src='+volume+',dst=/data', NEO4J_IMAGE)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--name', default='cybersoc-graph-review')
    p.add_argument('--volume', default='cybersoc-graph-review-data')
    p.add_argument('--image', default=os.environ.get('GRAPH_WORKER_IMAGE', 'cybersoc-ai-dev:latest'))
    p.add_argument('command', choices=['start', 'readonly', 'stop', 'status', 'run', 'test'])
    p.add_argument('args', nargs=argparse.REMAINDER)
    a = p.parse_args(argv)
    live_build = None
    if a.command == 'test':
        tests = argparse.ArgumentParser(prog='graph_service.py test')
        tests.add_argument('--build', default='artifacts/graph-live/build')
        fixture = (ROOT / tests.parse_args(a.args).build).resolve()
        if not fixture.is_relative_to((ROOT / 'artifacts').resolve()):
            tests.error('Live fixture must be inside repository artifacts/')
        live_build = fixture.relative_to(ROOT).as_posix()
    if any(not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,100}', value) for value in (a.name, a.volume)):
        p.error('Invalid local container/volume identity')
    if a.command == 'start':
        start(a.name, a.volume, False)
    elif a.command == 'readonly':
        info = owned(a.name)
        if not info:
            raise ValueError('Start the task-owned store first')
        mounted = [m['Name'] for m in info['Mounts'] if m['Destination'] == '/data' and m['Type'] == 'volume']
        if mounted != [a.volume]:
            raise ValueError('Data volume mismatch')
        docker('stop', a.name)
        docker('rm', a.name)  # The labelled owned container only; the data volume is retained.
        start(a.name, a.volume, True)
    elif a.command == 'stop':
        if owned(a.name):
            docker('stop', a.name)
            docker('rm', a.name)
    elif a.command == 'status':
        info = owned(a.name)
        print(json.dumps({'present': info is not None, 'running': bool(info and info['State']['Running'])}))
    else:
        if a.command == 'run' and not a.args:
            p.error('Supply a rag.graph.run command')
        command = a.args[0] if a.command == 'run' else 'test'
        needs_store = command in {'load', 'restore', 'verify', 'retrieve', 'evaluate', 'test'}
        if needs_store and not (owned(a.name) or {}).get('State', {}).get('Running'):
            raise ValueError('Task-owned Neo4j is not running')
        image = docker('image', 'inspect', '--format', '{{.Id}}', a.image, capture=True).stdout.strip()
        if not re.fullmatch(r'sha256:[a-f0-9]{64}', image):
            raise ValueError('Worker image must resolve to a content identity')
        commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        dirty = bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip())
        artifacts = ROOT/'artifacts'
        artifacts.mkdir(exist_ok=True)
        args = ['run', '--rm', '--pull=never', '--read-only', '--memory', '3g', '--memory-swap', '3g',
            '--cpus', '2', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
            '--network', 'container:'+a.name if needs_store else 'none',
            '--tmpfs', '/tmp:rw,nosuid,nodev,size=128m',
            '--mount', 'type=bind,src='+str(ROOT)+',dst=/workspace,readonly',
            '--mount', 'type=bind,src='+str(artifacts)+',dst=/workspace/artifacts', '-w', '/workspace',
            '-e', 'CYBERSOC_RUN_COMMIT='+commit, '-e', 'CYBERSOC_RUN_DIRTY='+str(dirty).lower(),
            '-e', 'GRAPH_EXECUTION_IMAGE='+image, '-e', 'PYTHONUTF8=1']
        if needs_store:
            args += ['-e', 'GRAPH_ISOLATED_NO_AUTH=1']
        if a.command == 'test':
            args += ['-e', 'GRAPH_LIVE_TESTS=1', '-e', 'GRAPH_LIVE_BUILD='+live_build]
        args += ['--entrypoint', 'python', image, '-B', '-m']
        args += ['rag.graph.run', *a.args] if a.command == 'run' else ['unittest', 'discover', '-s', 'tests/graph_live', '-v']
        # Readiness is bounded and uses only a fixed health query in the owned container.
        if needs_store:
            deadline = time.monotonic()+90
            while True:
                try:
                    probe = subprocess.run(['docker','exec',a.name,'cypher-shell','-a','bolt://localhost:7687','RETURN 1'],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    ready = probe.returncode == 0
                except subprocess.TimeoutExpired:
                    ready = False
                if ready:
                    break
                if time.monotonic() > deadline:
                    raise TimeoutError('Neo4j did not become ready; inspect its container logs')
                time.sleep(1)
        return docker(*args).returncode
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, TimeoutError) as exc:
        raise SystemExit(str(exc))
