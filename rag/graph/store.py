"""Neo4j access: retrieval gets read-only named templates; only the loader can write."""
import re
import time
from urllib.parse import urlsplit

from ai.runtime.contracts import RunnerTimeout, RunnerUnavailable

from .queries import CONSTRAINTS, PARAMS, READ, WRITE_NODES, WRITE_RELATIONSHIPS

UID = re.compile(r'^KG-[a-f0-9]{64}$')
INDICATORS = {'ipv4', 'ipv6', 'domain', 'md5', 'sha1', 'sha256'}


def check_params(params, maximum):
    if set(params) - PARAMS:
        raise ValueError('Unknown query parameter')
    limit = params.get('limit')
    if type(limit) is not int or not 1 <= limit <= maximum:
        raise ValueError('Invalid query limit')
    uids = params.get('anchor_uids')
    if uids is not None and (not isinstance(uids, list) or len(uids) > 500
                             or any(not isinstance(u, str) or not UID.fullmatch(u) for u in uids)):
        raise ValueError('Invalid anchor identities')
    if 'exclude_uid' in params and not UID.fullmatch(str(params['exclude_uid'])):
        raise ValueError('Invalid excluded identity')
    terms = params.get('terms', [])
    if (not isinstance(terms, list) or len(terms) > 32
            or any(not isinstance(t, str) or not re.fullmatch(r'[a-z][a-z0-9]{2,39}', t) for t in terms)):
        raise ValueError('Invalid lexical reference terms')
    pairs = params.get('pairs', [])
    if not isinstance(pairs, list) or len(pairs) > 100:
        raise ValueError('Too many indicator pairs')
    for p in pairs:
        if (set(p) != {'type', 'value'} or p['type'] not in INDICATORS or not isinstance(p['value'], str)
                or not 0 < len(p['value']) <= 1024):
            raise ValueError('Invalid indicator pair')


class Store:
    """Trusted composition: credentials come from the environment/secret store, never from model text."""

    def __init__(self, uri, user, password, *, database='neo4j', timeout=5.0, maximum=1000, driver=None):
        parsed = urlsplit(uri)
        if (parsed.scheme != 'bolt' or parsed.hostname not in {'127.0.0.1', 'localhost', 'neo4j'}
                or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment
                or database != 'neo4j' or not 0 < timeout <= 60 or not 1 <= maximum <= 1000):
            raise ValueError('Only a local/task-owned bolt endpoint is allowed')
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError('Invalid Bolt port')
        if driver is None:
            from neo4j import GraphDatabase
            driver = GraphDatabase.driver(uri, auth=(user, password) if user else None,
                connection_timeout=timeout, connection_acquisition_timeout=timeout,
                max_transaction_retry_time=0, max_connection_pool_size=2)
        self.driver, self.database, self.timeout, self.maximum = driver, database, timeout, maximum
        self.deadline = None

    def ready(self, *, read_only=False):
        try:
            self.driver.verify_connectivity()
            if read_only:
                # A READ routing hint is not write protection. Verify enforcement
                # on the server. Roll back unconditionally if a write is allowed.
                from neo4j.exceptions import Neo4jError
                with self.driver.session(database=self.database) as session:
                    tx = session.begin_transaction(timeout=self.timeout)
                    try:
                        tx.run('CREATE (n:GraphReadOnlyProbe) RETURN n').consume()
                    except Neo4jError as exc:
                        if not any(x in exc.code for x in ('Forbidden', 'ReadOnly', 'WriteOnReadOnly')):
                            raise
                    else:
                        raise ValueError('Graph retrieval requires server-enforced read-only access')
                    finally:
                        tx.rollback()
        except ValueError:
            raise
        except Exception as exc:
            raise RunnerUnavailable('Graph server readiness failed') from exc

    def read(self, name, **params):
        query = READ[name]  # KeyError for anything that is not a named template
        check_params(params, self.maximum)
        from neo4j import READ_ACCESS
        from neo4j.exceptions import Neo4jError, ServiceUnavailable, SessionExpired
        remaining = self.timeout if self.deadline is None else min(self.timeout, self.deadline-time.monotonic())
        if remaining <= 0:
            raise RunnerTimeout('Graph retrieval deadline exceeded')
        try:
            with self.driver.session(database=self.database, default_access_mode=READ_ACCESS) as session:
                with session.begin_transaction(timeout=remaining) as tx:
                    result = [record.data() for record in tx.run(query, params)]
            if self.deadline is not None and time.monotonic() > self.deadline:
                raise RunnerTimeout('Graph retrieval deadline exceeded')
            return result
        except (ServiceUnavailable, SessionExpired) as exc:
            raise RunnerUnavailable('Graph server unavailable') from exc
        except Neo4jError as exc:
            if 'Timeout' in exc.code or 'Terminated' in exc.code:
                raise RunnerTimeout('Graph query exceeded its deadline') from exc
            raise RunnerUnavailable('Graph query failed') from exc

    def write(self, query, rows):
        """Loader only. The query must be one of the literal write templates."""
        if not isinstance(self, IngestStore):
            raise ValueError('Retrieval store has no write capability')
        allowed = {*CONSTRAINTS, *WRITE_NODES.values(), *(v[2] for v in WRITE_RELATIONSHIPS.values())}
        if query not in allowed:
            raise ValueError('Not an approved write template')
        from neo4j import WRITE_ACCESS
        with self.driver.session(database=self.database, default_access_mode=WRITE_ACCESS) as session:
            with session.begin_transaction(timeout=self.timeout) as tx:
                tx.run(query, {'rows': rows}).consume()
                tx.commit()

    def close(self):
        self.driver.close()


class IngestStore(Store):
    """Explicit offline loader capability, never passed to generation or agents."""
