"""Populate an empty task-owned Neo4j from a sealed batch, then prove the content matches."""
from .queries import CONSTRAINTS, READ, WRITE_NODES, WRITE_RELATIONSHIPS
from .validate import validate_batch


def flat_node(n):
    p = {'uid': n['uid'], **n['properties']}
    if 'source_record_uids' in n:
        p['source_record_uids'] = list(n['source_record_uids'])
    return {'uid': n['uid'], 'properties': p}


def flat_edge(e):
    return {'uid': e['uid'], 'from_uid': e['from_uid'], 'to_uid': e['to_uid'],
            'properties': {'uid': e['uid'], 'source_record_uid': e['source_record_uid'], **e['properties']}}


def load_batch(store, batch, *, size=500):
    validate_batch(batch)
    existing = store.read('inventory_nodes', limit=1, after_uid='')
    if existing:
        raise ValueError('Target database is not empty; use a new storage volume per build')
    for statement in CONSTRAINTS:
        store.write(statement, [])
    for label, query in WRITE_NODES.items():
        rows = [flat_node(n) for n in batch['nodes'] if n['label'] == label]
        for i in range(0, len(rows), size):
            store.write(query, rows[i:i + size])
    for kind, (_, _, query) in WRITE_RELATIONSHIPS.items():
        rows = [flat_edge(e) for e in batch['relationships'] if e['type'] == kind]
        for i in range(0, len(rows), size):
            store.write(query, rows[i:i + size])


def verify_loaded(store, batch):
    """Whole-inventory equality (uids, labels, properties, endpoints); counts alone are not proof."""
    validate_batch(batch)

    # Counts include records with missing/duplicate UIDs which keyset pagination
    # could otherwise skip. Equality of identities/properties is checked below.
    for name, expected in (('count_nodes', len(batch['nodes'])),
                           ('count_relationships', len(batch['relationships']))):
        if store.read(name, limit=1) != [{'total': expected}]:
            raise ValueError('Unexpected database record count')

    def inventory(template, maximum):
        found, after = {}, ''
        while True:
            rows = store.read(template, limit=min(500, maximum+1), after_uid=after)
            for r in rows:
                if not isinstance(r['uid'], str) or r['uid'] <= after or r['uid'] in found:
                    raise ValueError('Invalid or duplicate database identity')
                found[r['uid']] = r
            if len(found) > maximum:
                raise ValueError('Unexpected database records')
            if len(rows) < min(500, maximum+1):
                return found
            after = rows[-1]['uid']

    nodes = inventory('inventory_nodes', len(batch['nodes']))
    edges = inventory('inventory_relationships', len(batch['relationships']))
    want = {n['uid']: n for n in batch['nodes']}
    if set(nodes) != set(want) or len(nodes) != len(want):
        raise ValueError('Loaded node inventory differs from the sealed batch')
    for uid, n in want.items():
        if nodes[uid]['labels'] != [n['label']] or nodes[uid]['props'] != flat_node(n)['properties']:
            raise ValueError('Loaded node content differs from the sealed batch')
    if set(edges) != {e['uid'] for e in batch['relationships']}:
        raise ValueError('Loaded relationship inventory differs from the sealed batch')
    for e in batch['relationships']:
        got = edges[e['uid']]
        if (got['rel_type'], got['from_uid'], got['to_uid'], got['props']) != (
                e['type'], e['from_uid'], e['to_uid'], flat_edge(e)['properties']):
            raise ValueError('Loaded relationship content differs from the sealed batch')
    return {'nodes': len(nodes), 'relationships': len(edges)}


__all__ = ['load_batch', 'verify_loaded', 'READ']
