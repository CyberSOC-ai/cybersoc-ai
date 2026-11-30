# Ontologie et projection Neo4j

La version 1.1.0 conserve les types et identités de l'ontologie 1.0.0 issue du
PR #91 : User, Host, IPAddress, Alert, Vulnerability, Malware, AttackTechnique,
ThreatIndicator et SourceRecord. Les exemples historiques restent en version 1.0.0.

L'extension ajoute Document (identité `document_id` + `snapshot_ref`) et Weakness
(identité `cwe_id`). `DESCRIBES_TECHNIQUE`, `DESCRIBES_VULNERABILITY`,
`DESCRIBES_WEAKNESS` relient un document à son sujet explicite.
Les trois relations `REFERENCES_*` indiquent un identifiant explicitement mentionné
dans le texte vers une entité déjà connue. Elles ne constituent pas une attribution
de comportement à un incident. Ces types sont refusés dans un lot déclaré 1.0.0.

- [ontology-v1.json](schema/ontology-v1.json) : propriétés, clés d'identité et extrémités.
- [graph-batch.schema.json](schema/graph-batch.schema.json) : structure stricte du lot.
- [constraints.cypher](schema/constraints.cypher) : contraintes d'unicité et index Neo4j.
- [Validateur](../rag/graph/validate.py) : empreintes déterministes, provenance,
  intervalles, IP canoniques, cohérence des relations et des sous-techniques.
- [Pipeline et commandes](../rag/graph/README.md) : ETL, lecture, génération et restauration.

Les UID sont dérivés des clés d'identité canoniques. Une relation comprend aussi
l'identité de sa source ; deux sources peuvent donc porter deux assertions
distinctes. Les conflits de propriétés font échouer le build au lieu d'écraser
une valeur. Les propriétés obligatoires sont validées avant insertion, et toutes
les propriétés de la base sont comparées au build après chargement.

Les exemples sont synthétiques et ne démontrent aucune menace réelle. Une
assertion de source est conservée avec son contexte ; elle n'est pas transformée
en fait indépendamment confirmé.
