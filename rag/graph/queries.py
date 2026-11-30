"""Fixed, parameterized, literal Cypher. No model text, no string formatting, no APOC.

Retrieval uses READ only; WRITE belongs to the offline loader. Labels/types cannot be
parameters in Cypher, so each is spelled out literally and cross-checked against the
ontology by tests."""

CONSTRAINTS = (
    'CREATE CONSTRAINT kg_document_uid_unique IF NOT EXISTS FOR (n:Document) REQUIRE n.uid IS UNIQUE',
    'CREATE CONSTRAINT kg_weakness_uid_unique IF NOT EXISTS FOR (n:Weakness) REQUIRE n.uid IS UNIQUE',
    'CREATE CONSTRAINT kg_user_uid_unique IF NOT EXISTS FOR (n:User) REQUIRE n.uid IS UNIQUE',
    'CREATE CONSTRAINT kg_host_uid_unique IF NOT EXISTS FOR (n:Host) REQUIRE n.uid IS UNIQUE',
    'CREATE CONSTRAINT kg_ipaddress_uid_unique IF NOT EXISTS FOR (n:IPAddress) REQUIRE n.uid IS UNIQUE',
    'CREATE CONSTRAINT kg_alert_uid_unique IF NOT EXISTS FOR (n:Alert) REQUIRE n.uid IS UNIQUE',
    'CREATE CONSTRAINT kg_vulnerability_uid_unique IF NOT EXISTS FOR (n:Vulnerability) REQUIRE n.uid IS UNIQUE',
    'CREATE CONSTRAINT kg_malware_uid_unique IF NOT EXISTS FOR (n:Malware) REQUIRE n.uid IS UNIQUE',
    'CREATE CONSTRAINT kg_attacktechnique_uid_unique IF NOT EXISTS FOR (n:AttackTechnique) REQUIRE n.uid IS UNIQUE',
    'CREATE CONSTRAINT kg_threatindicator_uid_unique IF NOT EXISTS FOR (n:ThreatIndicator) REQUIRE n.uid IS UNIQUE',
    'CREATE CONSTRAINT kg_sourcerecord_uid_unique IF NOT EXISTS FOR (n:SourceRecord) REQUIRE n.uid IS UNIQUE',
    'CREATE INDEX kg_threatindicator_value IF NOT EXISTS FOR (n:ThreatIndicator) ON (n.indicator_type, n.value)',
)

WRITE_NODES = {
    'Document': 'UNWIND $rows AS row MERGE (n:Document {uid: row.uid}) SET n = row.properties',
    'Weakness': 'UNWIND $rows AS row MERGE (n:Weakness {uid: row.uid}) SET n = row.properties',
    'User': 'UNWIND $rows AS row MERGE (n:User {uid: row.uid}) SET n = row.properties',
    'Host': 'UNWIND $rows AS row MERGE (n:Host {uid: row.uid}) SET n = row.properties',
    'IPAddress': 'UNWIND $rows AS row MERGE (n:IPAddress {uid: row.uid}) SET n = row.properties',
    'Alert': 'UNWIND $rows AS row MERGE (n:Alert {uid: row.uid}) SET n = row.properties',
    'Vulnerability': 'UNWIND $rows AS row MERGE (n:Vulnerability {uid: row.uid}) SET n = row.properties',
    'Malware': 'UNWIND $rows AS row MERGE (n:Malware {uid: row.uid}) SET n = row.properties',
    'AttackTechnique': 'UNWIND $rows AS row MERGE (n:AttackTechnique {uid: row.uid}) SET n = row.properties',
    'ThreatIndicator': 'UNWIND $rows AS row MERGE (n:ThreatIndicator {uid: row.uid}) SET n = row.properties',
    'SourceRecord': 'UNWIND $rows AS row MERGE (n:SourceRecord {uid: row.uid}) SET n = row.properties',
}

WRITE_RELATIONSHIPS = {
    'DESCRIBES_TECHNIQUE': ('Document', 'AttackTechnique', 'UNWIND $rows AS row MATCH (a:Document {uid: row.from_uid}) MATCH (b:AttackTechnique {uid: row.to_uid}) MERGE (a)-[r:DESCRIBES_TECHNIQUE {uid: row.uid}]->(b) SET r = row.properties'),
    'REFERENCES_TECHNIQUE': ('Document', 'AttackTechnique', 'UNWIND $rows AS row MATCH (a:Document {uid: row.from_uid}) MATCH (b:AttackTechnique {uid: row.to_uid}) MERGE (a)-[r:REFERENCES_TECHNIQUE {uid: row.uid}]->(b) SET r = row.properties'),
    'DESCRIBES_VULNERABILITY': ('Document', 'Vulnerability', 'UNWIND $rows AS row MATCH (a:Document {uid: row.from_uid}) MATCH (b:Vulnerability {uid: row.to_uid}) MERGE (a)-[r:DESCRIBES_VULNERABILITY {uid: row.uid}]->(b) SET r = row.properties'),
    'REFERENCES_VULNERABILITY': ('Document', 'Vulnerability', 'UNWIND $rows AS row MATCH (a:Document {uid: row.from_uid}) MATCH (b:Vulnerability {uid: row.to_uid}) MERGE (a)-[r:REFERENCES_VULNERABILITY {uid: row.uid}]->(b) SET r = row.properties'),
    'DESCRIBES_WEAKNESS': ('Document', 'Weakness', 'UNWIND $rows AS row MATCH (a:Document {uid: row.from_uid}) MATCH (b:Weakness {uid: row.to_uid}) MERGE (a)-[r:DESCRIBES_WEAKNESS {uid: row.uid}]->(b) SET r = row.properties'),
    'REFERENCES_WEAKNESS': ('Document', 'Weakness', 'UNWIND $rows AS row MATCH (a:Document {uid: row.from_uid}) MATCH (b:Weakness {uid: row.to_uid}) MERGE (a)-[r:REFERENCES_WEAKNESS {uid: row.uid}]->(b) SET r = row.properties'),
    'MENTIONS_HOST': ('Alert', 'Host',
        'UNWIND $rows AS row MATCH (a:Alert {uid: row.from_uid}) MATCH (b:Host {uid: row.to_uid}) '
        'MERGE (a)-[r:MENTIONS_HOST {uid: row.uid}]->(b) SET r = row.properties'),
    'MENTIONS_USER': ('Alert', 'User',
        'UNWIND $rows AS row MATCH (a:Alert {uid: row.from_uid}) MATCH (b:User {uid: row.to_uid}) '
        'MERGE (a)-[r:MENTIONS_USER {uid: row.uid}]->(b) SET r = row.properties'),
    'MENTIONS_IP': ('Alert', 'IPAddress',
        'UNWIND $rows AS row MATCH (a:Alert {uid: row.from_uid}) MATCH (b:IPAddress {uid: row.to_uid}) '
        'MERGE (a)-[r:MENTIONS_IP {uid: row.uid}]->(b) SET r = row.properties'),
    'HAS_IP': ('Host', 'IPAddress',
        'UNWIND $rows AS row MATCH (a:Host {uid: row.from_uid}) MATCH (b:IPAddress {uid: row.to_uid}) '
        'MERGE (a)-[r:HAS_IP {uid: row.uid}]->(b) SET r = row.properties'),
    'HAS_VULNERABILITY': ('Host', 'Vulnerability',
        'UNWIND $rows AS row MATCH (a:Host {uid: row.from_uid}) MATCH (b:Vulnerability {uid: row.to_uid}) '
        'MERGE (a)-[r:HAS_VULNERABILITY {uid: row.uid}]->(b) SET r = row.properties'),
    'MAPPED_TO': ('Alert', 'AttackTechnique',
        'UNWIND $rows AS row MATCH (a:Alert {uid: row.from_uid}) MATCH (b:AttackTechnique {uid: row.to_uid}) '
        'MERGE (a)-[r:MAPPED_TO {uid: row.uid}]->(b) SET r = row.properties'),
    'REFERS_TO_IP': ('ThreatIndicator', 'IPAddress',
        'UNWIND $rows AS row MATCH (a:ThreatIndicator {uid: row.from_uid}) MATCH (b:IPAddress {uid: row.to_uid}) '
        'MERGE (a)-[r:REFERS_TO_IP {uid: row.uid}]->(b) SET r = row.properties'),
    'INDICATES': ('ThreatIndicator', 'Malware',
        'UNWIND $rows AS row MATCH (a:ThreatIndicator {uid: row.from_uid}) MATCH (b:Malware {uid: row.to_uid}) '
        'MERGE (a)-[r:INDICATES {uid: row.uid}]->(b) SET r = row.properties'),
    'USES': ('Malware', 'AttackTechnique',
        'UNWIND $rows AS row MATCH (a:Malware {uid: row.from_uid}) MATCH (b:AttackTechnique {uid: row.to_uid}) '
        'MERGE (a)-[r:USES {uid: row.uid}]->(b) SET r = row.properties'),
    'SUBTECHNIQUE_OF': ('AttackTechnique', 'AttackTechnique',
        'UNWIND $rows AS row MATCH (a:AttackTechnique {uid: row.from_uid}) MATCH (b:AttackTechnique {uid: row.to_uid}) '
        'MERGE (a)-[r:SUBTECHNIQUE_OF {uid: row.uid}]->(b) SET r = row.properties'),
}

READ = {
    'count_nodes': 'MATCH (n) RETURN count(n) AS total LIMIT $limit',
    'count_relationships': 'MATCH ()-[r]->() RETURN count(r) AS total LIMIT $limit',
    'mapped_to': (
        'MATCH (a:Alert)-[r:MAPPED_TO]->(b:AttackTechnique) WHERE a.uid IN $anchor_uids '
        'MATCH (rs:SourceRecord {uid: r.source_record_uid}) '
        "RETURN r.uid AS relationship_uid, type(r) AS rel_type, 'Alert' AS from_label, properties(a) AS from_props, "
        "'AttackTechnique' AS to_label, properties(b) AS to_props, properties(rs) AS assertion "
        'ORDER BY relationship_uid LIMIT $limit'),
    'has_vulnerability': (
        'MATCH (a:Host)-[r:HAS_VULNERABILITY]->(b:Vulnerability) WHERE a.uid IN $anchor_uids '
        'MATCH (rs:SourceRecord {uid: r.source_record_uid}) '
        "RETURN r.uid AS relationship_uid, type(r) AS rel_type, 'Host' AS from_label, properties(a) AS from_props, "
        "'Vulnerability' AS to_label, properties(b) AS to_props, properties(rs) AS assertion "
        'ORDER BY relationship_uid LIMIT $limit'),
    'refers_to_ip': (
        'MATCH (a:ThreatIndicator)-[r:REFERS_TO_IP]->(b:IPAddress) WHERE b.uid IN $anchor_uids '
        'AND (a.valid_from IS NULL OR datetime(a.valid_from) <= datetime($until)) '
        'AND (a.valid_until IS NULL OR datetime(a.valid_until) >= datetime($until)) '
        'MATCH (rs:SourceRecord {uid: r.source_record_uid}) '
        "RETURN r.uid AS relationship_uid, type(r) AS rel_type, 'ThreatIndicator' AS from_label, properties(a) AS from_props, "
        "'IPAddress' AS to_label, properties(b) AS to_props, properties(rs) AS assertion "
        'ORDER BY relationship_uid LIMIT $limit'),
    'indicates': (
        'MATCH (a:ThreatIndicator)-[r:INDICATES]->(b:Malware) WHERE a.uid IN $anchor_uids '
        'AND (a.valid_from IS NULL OR datetime(a.valid_from) <= datetime($until)) '
        'AND (a.valid_until IS NULL OR datetime(a.valid_until) >= datetime($until)) '
        'MATCH (rs:SourceRecord {uid: r.source_record_uid}) '
        "RETURN r.uid AS relationship_uid, type(r) AS rel_type, 'ThreatIndicator' AS from_label, properties(a) AS from_props, "
        "'Malware' AS to_label, properties(b) AS to_props, properties(rs) AS assertion "
        'ORDER BY relationship_uid LIMIT $limit'),
    'uses': (
        'MATCH (a:Malware)-[r:USES]->(b:AttackTechnique) WHERE a.uid IN $anchor_uids '
        'MATCH (rs:SourceRecord {uid: r.source_record_uid}) '
        "RETURN r.uid AS relationship_uid, type(r) AS rel_type, 'Malware' AS from_label, properties(a) AS from_props, "
        "'AttackTechnique' AS to_label, properties(b) AS to_props, properties(rs) AS assertion "
        'ORDER BY relationship_uid LIMIT $limit'),
    'subtechnique_of': (
        'MATCH (a:AttackTechnique)-[r:SUBTECHNIQUE_OF]->(b:AttackTechnique) WHERE a.uid IN $anchor_uids '
        'MATCH (rs:SourceRecord {uid: r.source_record_uid}) '
        "RETURN r.uid AS relationship_uid, type(r) AS rel_type, 'AttackTechnique' AS from_label, properties(a) AS from_props, "
        "'AttackTechnique' AS to_label, properties(b) AS to_props, properties(rs) AS assertion "
        'ORDER BY relationship_uid LIMIT $limit'),
    'mentions_host': (
        'MATCH (a:Alert)-[r:MENTIONS_HOST]->(b:Host) WHERE b.uid IN $anchor_uids AND a.uid <> $exclude_uid '
        'AND datetime(a.timestamp) >= datetime($since) AND datetime(a.timestamp) <= datetime($until) '
        'MATCH (rs:SourceRecord {uid: r.source_record_uid}) '
        "RETURN r.uid AS relationship_uid, type(r) AS rel_type, 'Alert' AS from_label, properties(a) AS from_props, "
        "'Host' AS to_label, properties(b) AS to_props, properties(rs) AS assertion "
        'ORDER BY relationship_uid LIMIT $limit'),
    'mentions_user': (
        'MATCH (a:Alert)-[r:MENTIONS_USER]->(b:User) WHERE b.uid IN $anchor_uids AND a.uid <> $exclude_uid '
        'AND datetime(a.timestamp) >= datetime($since) AND datetime(a.timestamp) <= datetime($until) '
        'MATCH (rs:SourceRecord {uid: r.source_record_uid}) '
        "RETURN r.uid AS relationship_uid, type(r) AS rel_type, 'Alert' AS from_label, properties(a) AS from_props, "
        "'User' AS to_label, properties(b) AS to_props, properties(rs) AS assertion "
        'ORDER BY relationship_uid LIMIT $limit'),
    'mentions_ip': (
        'MATCH (a:Alert)-[r:MENTIONS_IP]->(b:IPAddress) WHERE b.uid IN $anchor_uids AND a.uid <> $exclude_uid '
        'AND datetime(a.timestamp) >= datetime($since) AND datetime(a.timestamp) <= datetime($until) '
        'MATCH (rs:SourceRecord {uid: r.source_record_uid}) '
        "RETURN r.uid AS relationship_uid, type(r) AS rel_type, 'Alert' AS from_label, properties(a) AS from_props, "
        "'IPAddress' AS to_label, properties(b) AS to_props, properties(rs) AS assertion "
        'ORDER BY relationship_uid LIMIT $limit'),
    'indicator_match': (
        'UNWIND $pairs AS p MATCH (x:ThreatIndicator {indicator_type: p.type, value: p.value}) '
        'WHERE (x.valid_from IS NULL OR datetime(x.valid_from) <= datetime($until)) '
        'AND (x.valid_until IS NULL OR datetime(x.valid_until) >= datetime($until)) '
        'RETURN x.uid AS node_uid, properties(x) AS props ORDER BY node_uid LIMIT $limit'),
    'source_records': (
        'MATCH (s:SourceRecord) WHERE s.uid IN $anchor_uids '
        'RETURN s.uid AS node_uid, properties(s) AS props ORDER BY node_uid LIMIT $limit'),
    'reference_nodes': (
        'MATCH (n) WHERE n.uid IN $anchor_uids AND (n:AttackTechnique OR n:Vulnerability OR n:Weakness) '
        'RETURN n.uid AS node_uid, properties(n) AS props ORDER BY node_uid LIMIT $limit'),
    'reference_documents': (
        'MATCH (a:Document)-[r:DESCRIBES_TECHNIQUE|DESCRIBES_VULNERABILITY|DESCRIBES_WEAKNESS|'
        'REFERENCES_TECHNIQUE|REFERENCES_VULNERABILITY|REFERENCES_WEAKNESS]->(b) '
        'WHERE b.uid IN $anchor_uids '
        'RETURN DISTINCT a.uid AS node_uid, properties(a) AS props ORDER BY node_uid LIMIT $limit'),
    'reference_titles': (
        'MATCH (d:Document) WITH d, [term IN $terms WHERE toLower(d.title) CONTAINS term] AS hits '
        'WHERE size(hits) > 0 RETURN d.uid AS node_uid, properties(d) AS props, size(hits) AS matches '
        'ORDER BY matches DESC, d.document_id LIMIT $limit'),
    'document_subjects': (
        'MATCH (d:Document)-[:DESCRIBES_TECHNIQUE|DESCRIBES_VULNERABILITY|DESCRIBES_WEAKNESS|'
        'REFERENCES_TECHNIQUE|REFERENCES_VULNERABILITY|REFERENCES_WEAKNESS]->(s) '
        'WHERE d.uid IN $anchor_uids RETURN DISTINCT s.uid AS node_uid, properties(s) AS props '
        'ORDER BY node_uid LIMIT $limit'),
    'inventory_nodes': (
        "MATCH (n) WHERE $after_uid = '' OR n.uid > $after_uid RETURN n.uid AS uid, labels(n) AS labels, properties(n) AS props ORDER BY uid LIMIT $limit"),
    'inventory_relationships': (
        "MATCH (a)-[r]->(b) WHERE $after_uid = '' OR r.uid > $after_uid RETURN r.uid AS uid, type(r) AS rel_type, a.uid AS from_uid, b.uid AS to_uid, "
        'properties(r) AS props ORDER BY uid LIMIT $limit'),
}
# Each READ entry is a tuple of adjacent string literals; Python concatenates them at compile time.
FORBIDDEN = ('CREATE', 'MERGE', 'DELETE', 'DETACH', 'SET', 'REMOVE', 'DROP', 'CALL', 'LOAD', 'FOREACH', 'APOC')
PARAMS = {'anchor_uids', 'exclude_uid', 'limit', 'pairs', 'after_uid', 'since', 'until', 'terms'}


def assert_read_only(text):
    import re
    words = set(re.findall(r'[A-Za-z_]+', re.sub(r"'[^']*'", '', text)))
    if words & set(FORBIDDEN) or '{{' in text or '%' in text:
        raise ValueError('Read template contains a forbidden clause')
    if '$limit' not in text:
        raise ValueError('Read template is unbounded')
    return text


for _name, _text in READ.items():
    assert_read_only(_text)
