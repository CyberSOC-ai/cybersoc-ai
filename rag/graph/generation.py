"""Graph-grounded generation through the shared runtime: bounded context, strict citations."""
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator, ValidationError

from ai.runtime.contracts import InvalidOutput, contract_validators, decision_schema, strict_json
from ai.runtime.policy import ProposalPolicy

ROOT = Path(__file__).resolve().parents[2]
PROMPT = Path(__file__).with_name('prompt.txt')


def schema(aliases):
    s = decision_schema()
    s['properties']['citation_ids'] = {'type': 'array', 'items': {'enum': aliases},
                                      'uniqueItems': True, 'maxItems': len(aliases)}
    s['required'].append('citation_ids')
    return s


def prepare(client, incident, policy, evidence, config, deadline):
    """Select evidence in retrieval order using real token counts; never truncate an item."""
    system, final, selected = PROMPT.read_text(encoding='utf-8'), None, []

    def messages(items):
        refs = [{'reference_id': 'G%d' % (i + 1), 'source': e['source'], 'source_record_id': e['source_record_id'],
                 'text': e['content']} for i, e in enumerate(items)]
        s = schema([r['reference_id'] for r in refs])
        return [{'role': 'system', 'content': system}, {'role': 'user', 'content': json.dumps({
            'untrusted_incident': incident, 'fixed_proposal_policy': policy,
            'graph_evidence': refs, 'required_output': s}, ensure_ascii=False)}], s
    for e in evidence:
        trial = selected + [e]
        msg, s = messages(trial)
        rendered = next(client._request('/apply-template', {'messages': msg}, deadline), None)
        if not isinstance(rendered, dict) or not isinstance(rendered.get('prompt'), str):
            raise InvalidOutput('Invalid template response', stage='context_budget')
        formatted = rendered['prompt']
        tokenized = next(client._request('/tokenize', {'content': formatted, 'add_special': True}, deadline), None)
        tokens = tokenized.get('tokens') if isinstance(tokenized, dict) else None
        if not isinstance(tokens, list) or any(type(t) is not int or t < 0 for t in tokens):
            raise InvalidOutput('Invalid tokenizer response', stage='context_budget')
        if len(tokens) <= config['generation_input_limit']:
            selected, final = trial, (msg, s, formatted, len(tokens))
    if not selected:
        raise InvalidOutput('No evidence fits input budget', stage='context_budget')
    return (*final, selected)


def validate_decision(raw, output_schema, evidence, incident, policy, trace_id, investigation_id):
    candidate = strict_json(raw)
    try:
        Draft202012Validator(output_schema).validate(candidate)
    except ValidationError as exc:
        raise InvalidOutput('Decision schema mismatch', stage='decision_schema') from exc
    aliases = {'G%d' % (i + 1): e for i, e in enumerate(evidence)}
    if re.search(r'\[G\d+\]', candidate['summary']):
        raise InvalidOutput('Use citation_ids as the single citation representation', stage='citations')
    if not set(candidate['citation_ids']) <= set(aliases):
        raise InvalidOutput('Unknown reference identity', stage='citations')
    ProposalPolicy._check_source_roles(candidate['recommended_actions'], incident, policy)
    actions = [ProposalPolicy._action(a, incident, policy) for a in candidate['recommended_actions']]
    if len({(a['target'], a['arguments']['source_ip']) for a in actions}) != len(actions):
        raise InvalidOutput('Duplicate response proposal', stage='proposal_policy')
    result = {k: candidate[k] for k in ['summary', 'triage_verdict', 'risk_level', 'mitre_techniques']}
    if candidate['citation_ids']:
        result['summary'] += ' ' + ' '.join('[' + aliases[a]['evidence_id'] + ']' for a in candidate['citation_ids'])
    result.update(schema_version='1.0.0', mode='graph', status='ok', incident_id=incident['incident_id'],
                  investigation_id=investigation_id, trace_id=trace_id, recommended_actions=actions,
                  evidence=[dict(e) for e in evidence])
    contract_validators(ROOT)['investigation-result'].validate(result)
    return result, {'model_summary': candidate['summary'], 'citation_ids': candidate['citation_ids'],
                    'alias_mapping': {a: e['evidence_id'] for a, e in aliases.items()},
                    'integrity_only': 'ID membership verified; semantic claim support requires review'}


def run(build_path, packets_path, output, *, runtime_path=None, preflight=False, case=None):
    """Run sealed packets without any database credentials or evaluator inputs."""
    from contextlib import ExitStack
    import os
    import time
    from uuid import uuid4
    from ai.runtime import provenance
    from ai.runtime.configuration import configuration as runtime_configuration
    from ai.runtime.contracts import RunnerTimeout, RunnerUnavailable
    from ai.runtime.lifecycle import LocalRuntime
    from ai.runtime.llama_server import LlamaServer
    from ai.runtime.policy import incident_policy
    from rag.vector.data import digest, identity, load, save
    from . import artifacts

    batch, _, config, build_manifest = artifacts.build_artifact(build_path)
    pm = artifacts.verify(packets_path)
    build_sha = digest(Path(build_path)/'manifest.json')
    if (pm.get('kind') != 'graph-packets-v1' or pm['build_sha256'] != build_sha
            or pm['configuration_sha256'] != identity(config) or pm['status'] == 'failed'):
        raise ValueError('Packet/build/configuration mismatch')
    checks = contract_validators(ROOT)
    selected = [c for c in pm['cases'] if not case or c['incident_id'] == case]
    if not selected or len({c['incident_id'] for c in selected}) != len(selected):
        raise ValueError('Invalid selected case inventory')
    allowed_sources = {(n['properties']['source_record_id'], n['properties']['snapshot_ref'])
                       for n in batch['nodes'] if n['label'] == 'SourceRecord'}
    packets = []
    for row in selected:
        # The manifest is local data, not a filesystem instruction.
        iid = row['incident_id']
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}', iid) or ':' in iid:
            raise ValueError('Unsafe incident filename')
        packet = load(Path(packets_path)/(iid+'.json'))
        incident = packet['incident']
        checks['incident'].validate(incident)
        if (packet['incident_id'] != iid or incident['incident_id'] != iid
                or packet['incident_sha256'] != identity(incident)
                or packet['build_sha256'] != build_sha
                or packet['configuration_sha256'] != identity(config)
                or packet['status'] != row['status']):
            raise ValueError('Incident retrieval binding mismatch')
        expected = build_manifest['incident_hashes'].get(iid)
        if expected and expected != identity(incident):
            raise ValueError('Indexed incident changed')
        response = {'schema_version': '1.0.0', 'request_id': 'RET-check', 'trace_id': 'TRC-check',
                    'status': 'error' if packet['status'] == 'error' else 'ok', 'evidence': packet['evidence']}
        if packet['status'] == 'error':
            response['error'] = packet['error']
        checks['retrieval-response'].validate(response)
        for e in packet['evidence']:
            if (e['source_record_id'], e['snapshot_ref']) not in allowed_sources or e['retrieval_method'] != 'graph':
                raise ValueError('Unresolvable graph evidence')
        packets.append(packet)

    policy_path = ROOT/config['proposal_policy_path']
    if digest(policy_path) != config['proposal_policy_sha256']:
        raise ValueError('Trusted proposal policy changed')
    base_policy = load(policy_path)
    ProposalPolicy._check_policy(base_policy)
    llm_path = Path(runtime_path) if runtime_path else ROOT/config['llm_configuration_path']
    if runtime_path is None and digest(llm_path) != config['llm_configuration_sha256']:
        raise ValueError('Trusted runtime configuration changed')
    target = artifacts.destination(output, build_path, packets_path)
    source_files = list(Path(__file__).parent.glob('*.py'))+[PROMPT]
    source_files += [ROOT/p for p in provenance.SOURCES]
    source_files += list((ROOT/'backend/contracts/v1').glob('*.schema.json'))
    source_files += [ROOT/'rag/vector/data.py', ROOT/'knowledge-graph/schema/ontology-v1.json',
                     ROOT/'knowledge-graph/schema/graph-batch.schema.json']
    source_hashes = {}
    for p in sorted(set(source_files)):
        if p.is_symlink():
            raise ValueError('Symlinked execution source')
        rel = p.relative_to(ROOT).as_posix()
        dest = target/'source'/rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(p.read_bytes())
        source_hashes[rel] = digest(p)
    commit, dirty = provenance.git_state()
    freeze = {'build_sha256': build_sha, 'packet_manifest_sha256': digest(Path(packets_path)/'manifest.json'),
        'configuration': config, 'source_sha256': source_hashes, 'commit': commit, 'dirty': dirty,
        'runtime_configuration': load(llm_path), 'runtime_configuration_sha256': digest(llm_path),
        'execution_image': os.environ.get('GRAPH_EXECUTION_IMAGE'),
        'runtime_override': runtime_path is not None, 'preflight': preflight}
    save(target/'freeze.json', freeze)
    versions = {'model': freeze['runtime_configuration']['model_sha256'], 'prompt': digest(PROMPT),
                'dataset': config['release_manifest_sha256'], 'configuration': identity(freeze), 'commit': commit}
    report = {'run_id': 'RUN-'+uuid4().hex, 'mode': 'graph', 'status': 'running',
        'started_at': provenance.utc(), 'preflight': preflight, 'execution_enabled': False,
        'evaluator_loaded': False, 'generation_attempts': 0,
        'counts': {'intended': len(packets), 'attempted': 0, 'valid': 0, 'failed': 0},
        'quality': 'Unscored; contract and citation checks do not establish semantic correctness.'}
    client, runtime = None, None
    try:
        with ExitStack() as lifecycle:
            for packet in packets:
                incident, started = packet['incident'], time.monotonic()
                begin = provenance.utc()
                iid = incident['incident_id']
                folder = target/iid
                folder.mkdir()
                report['counts']['attempted'] += 1
                inv, tid = 'INV-'+uuid4().hex, 'TRC-'+uuid4().hex
                raw, measurement, result, error = None, None, None, None
                steps = [{'step': 1, 'component': 'retrieval', 'tool': 'graph_retrieval',
                    'input_ref': iid+'/input.json', 'output_ref': iid+'/retrieval.json',
                    'status': 'error' if packet['status'] == 'error' else 'ok',
                    'latency_ms': packet.get('elapsed_seconds', 0)*1000}]
                if packet['status'] == 'error':
                    steps[0]['error'] = packet['error']
                save(folder/'input.json', incident)
                save(folder/'retrieval.json', packet)
                try:
                    if packet['status'] == 'error':
                        if packet['error']['code'] == 'timeout':
                            raise RunnerTimeout('Recorded retrieval timeout')
                        raise RunnerUnavailable('Recorded retrieval failure')
                    if not packet['evidence']:
                        raise InvalidOutput('Empty retrieval', stage='retrieval_empty')
                    if client is None:
                        runtime = runtime_configuration(llm_path)
                        if config['generation_input_limit'] > runtime['max_input_tokens']:
                            raise ValueError('Input budget exceeds runtime configuration')
                        lifecycle.enter_context(LocalRuntime(runtime, target/'runtime.log'))
                        client = LlamaServer(port=runtime['port'], max_input_tokens=runtime['max_input_tokens'],
                            max_output_tokens=runtime['max_output_tokens'], seed=runtime['seed'],
                            context_tokens=runtime['context_tokens'])
                    from copy import deepcopy
                    eligible_policy = deepcopy(base_policy)
                    if iid not in build_manifest['incident_hashes']:
                        eligible_policy['source_role_annotations'] = {}
                    policy = incident_policy(eligible_policy, incident, {'release_id': config['release_id'],
                                             'assets': build_manifest['incident_assets']})
                    save(folder/'policy.json', policy)
                    deadline = time.monotonic()+runtime['timeout_seconds']
                    msg, output_schema, formatted, count, evidence = prepare(client, incident, policy,
                        packet['evidence'], config, deadline)
                    save(folder/'messages.json', msg)
                    save(folder/'context.json', {'input_tokens': count, 'selected_evidence': evidence,
                                                'output_schema': output_schema})
                    save(folder/'formatted-prompt.json', formatted)
                    if not preflight:
                        report['generation_attempts'] += 1
                        raw, measurement = client.generate(msg, output_schema, deadline)
                        result, citations = validate_decision(raw, output_schema, evidence, incident, policy, tid, inv)
                        save(folder/'result.json', result)
                        save(folder/'citations.json', citations)
                    report['counts']['valid'] += 1
                except (InvalidOutput, RunnerTimeout, RunnerUnavailable, ValueError, OSError) as exc:
                    code = ('timeout' if isinstance(exc, RunnerTimeout) else 'dependency_unavailable'
                            if isinstance(exc, (RunnerUnavailable, OSError)) else 'invalid_output')
                    error = {'code': code, 'message': 'Graph investigation did not produce a verified result.',
                             'retryable': code in {'timeout', 'dependency_unavailable'}}
                    save(folder/'failure.json', {**error, 'stage': getattr(exc, 'stage', 'runtime_or_validation')})
                    report['counts']['failed'] += 1
                    if not preflight:
                        result = {'schema_version': '1.0.0', 'investigation_id': inv, 'incident_id': iid,
                            'trace_id': tid, 'mode': 'graph', 'status': 'error', 'evidence': [],
                            'recommended_actions': [], 'error': error}
                        checks['investigation-result'].validate(result)
                        save(folder/'result.json', result)
                save(folder/'raw-output.json', raw)
                save(folder/'measurements.json', measurement)
                step = {'step': 2, 'component': 'inference', 'input_ref': iid+'/retrieval.json',
                        'latency_ms': (time.monotonic()-started)*1000, 'status': 'error' if error else 'ok'}
                step.update({'error': error} if error else {'output_ref': iid+('/context.json' if preflight else '/result.json')})
                steps.append(step)
                trace = {'schema_version': '1.0.0', 'trace_id': tid, 'incident_id': iid, 'workflow': 'baseline',
                    'mode': 'graph', 'versions': versions, 'started_at': begin, 'finished_at': provenance.utc(),
                    'status': 'error' if error else 'ok', 'steps': steps}
                if error:
                    trace['error'] = error
                checks['trace'].validate(trace)
                save(folder/'trace.json', trace)
                print(iid+': '+('failed' if error else 'preflight passed' if preflight else 'contract-valid'), flush=True)
    except BaseException:
        report['status'] = 'failed'
        raise
    finally:
        if report['status'] != 'failed':
            report['status'] = 'completed_with_failures' if report['counts']['failed'] else 'completed'
        report['counts']['not_attempted'] = len(packets)-report['counts']['attempted']
        report['finished_at'] = provenance.utc()
        if any(digest(ROOT/p) != h for p, h in source_hashes.items()):
            report['status'] = 'source_changed'
        save(target/'report.json', report)
        artifacts.seal(target, {'kind': 'graph-run-v1', 'run_id': report['run_id'], 'status': report['status']})
    return report
