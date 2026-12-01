# Graph RAG — pipeline local

Implémentation de travail de l'issue #97, à relire avant commit. Elle utilise
une recherche lexicale servant de points d'entrée au graphe Neo4j, des requêtes
Cypher fixes, puis le runtime Qwen/llama.cpp partagé. Pour #99/#100, sa famille
est **lexical-seeded graph retrieval**, pas « Graph pur » ; `mode=graph` reste
l'identifiant du contrat. Ce n'est pas le mode Hybrid Vector+Graph de #100.
L'API HTTP (#98), Hybrid (#100), les agents et l'interface ne font pas partie
de ce pipeline. L'acceptation B0/R1 et la reproduction par un coéquipier restent
des étapes distinctes. Voir les observations dans [EVALUATION.md](EVALUATION.md).
Le [rejeu Docker local](DOCKER_REPLAY.md) contient les résultats du parcours réel,
les corrections révélées et les limites restantes.
L'extension d'ontologie et la dérogation locale aux comptes séparés sont proposées,
**sans accord d'Ahmed enregistré**, dans [ADR-003](../../docs/adr/ADR-003.md).

## Flux et données

```mermaid
flowchart TD
  A[Release locale vérifiée par SHA-256] --> B[knowledge : documents MITRE, CVE, CWE, guides]
  A --> C[incidents/inputs : incidents normalisés]
  B --> D[ETL déterministe et validation du schéma]
  C --> D
  W[Alertes Wazuh brutes optionnelles] --> D
  D --> E[Build portable : graphe, textes, sources, configuration, couverture]
  E --> F[Chargement dans une base Neo4j vide puis vérification exacte]
  F --> G[Base gelée en lecture seule]
  I[Incident à analyser] --> H[Entités, identifiants explicites et mots du descriptif]
  H --> J[Requêtes Cypher fixes, bornées et paramétrées]
  G --> J
  J --> K[Paquet de preuves avec sources et empreintes]
  K --> L[Budget réel de tokens puis Qwen local]
  L --> M[Validation JSON, citations et politique des propositions]
  M --> N[Résultat graph, trace, sorties brutes et rapport]
  Q[evaluation : questions et jugements séparés] --> R[Évaluation du retrieval uniquement]
  G --> R
```

Le graphe comprend les huit types métier demandés : `User`, `Host`, `IPAddress`,
`Alert`, `Vulnerability`, `Malware`, `AttackTechnique`, `ThreatIndicator`.
`SourceRecord` conserve la provenance. L'extension d'ontologie **1.1.0** ajoute
`Document` et `Weakness`, pour représenter aussi les guides opérationnels et CWE.
Voir [le schéma](../../knowledge-graph/README.md).

| Entrée | Comment elle entre | Ce qui est créé ou utilisé |
|---|---|---|
| Documents de la release | Liste explicite `knowledge/sources.json`, textes et snapshots vérifiés | Document, identifiants MITRE/CVE/CWE explicites, relations documentaires, provenance |
| Incidents normalisés | Fichiers déclarés `incidents/inputs/`, contrat v1 | Alert et mentions de host/user/IP ; scope par incident par défaut |
| Alerte Wazuh brute optionnelle | `--raw-alerts DOSSIER`, fichier `incident_id.json`, `id` égal au `source_event_id` | `MAPPED_TO` seulement pour les `rule.mitre.id` connus ; assertion du détecteur |
| Projection CTI/inventaire future | `knowledge/graph-batch.json` déclaré dans une nouvelle release | Lot validé, provenance vers des octets de connaissance déclarés ; conflits refusés |
| Incident nouveau | `retrieve --incident chemin.json` | Recherche, sans écriture dans le graphe ; politique sans annotations privilégiées du jeu B0 |
| Questions et jugements | Commande `evaluate` uniquement | Mesures de retrieval ; jamais chargés par l'ETL ou fournis au modèle |

Les fichiers `file/process/domain/hash` observés restent dans l'incident. Le graphe
v1 ne modélise pas les fichiers/processus. Les domaines et hashes servent à une
comparaison exacte avec les IOC si une source correspondante a été importée.
La release actuelle n'inclut pas de flux CTI ni d'historique SOC représentatif.
L'adaptateur de collecte de ces données appartient à #96 ; le pipeline ne les invente pas.

La recherche part des identités d'entités et des références littérales, par exemple
`CVE-2025-26465`. Elle peut aussi sélectionner des `Document` par correspondance
lexicale du titre, puis suivre leurs relations documentaires. Il n'y a pas
d'embeddings. Un titre correspondant à « SSH » fournit du contexte ; il ne crée
pas une relation « cet incident a utilisé cette technique ». Le parcours des
assertions peut suivre IOC → malware → technique → technique parente, jusqu'à
quatre sauts. L'historique est borné dans le temps et les IOC ont une validité temporelle.

Chaque preuve garde `source_record_id`, `snapshot_ref`, `evidence_id`,
`retrieval_method=graph`, `score=null`, `score_kind=none`. Le modèle reçoit des
alias G1… ; le code vérifie leur appartenance et rend les citations finales.
Cela contrôle l'intégrité des références, pas la vérité de chaque affirmation.

## Préparer et exécuter

Depuis la racine du dépôt, avec Python 3.12, Docker Desktop en mode Linux
x86_64 et plusieurs Go de mémoire disponibles. Sous Windows, `python` ci-dessous
peut être remplacé par `py -3.12`. Le lanceur hôte utilise seulement la bibliothèque
standard ; les dépendances Graph s'exécutent dans l'image de développement.

1. Restaurer `datasets/releases/shared-dev-v1` selon [le guide de données](../../datasets/SHARED_DEV_V1.md).
2. Restaurer les poids et le runtime avec leurs notices et empreintes selon
   [le guide commun](../../ai/runtime/README.md). Les commandes Graph ne téléchargent rien.
3. Construire les images et télécharger explicitement Neo4j :

```sh
docker compose build dev
docker build -f rag/graph/Dockerfile -t cybersoc-graph-runtime:local .
docker pull neo4j:5.26.0-community@sha256:5a015e53de1895e7eee1574ae0325cf8c4b89587222778108c594bdd45a474b5
```

Toutes les sorties ci-dessous doivent être de **nouveaux dossiers**. Pour relancer
une expérience, choisir d'autres noms. Les données volumineuses sont sous
`artifacts/`, ignoré par Git. Le nom et le volume de service doivent identifier
un seul build. Les commandes suivantes utilisent les noms par défaut :

```sh
python infrastructure/graph_service.py run build --output artifacts/graph-demo/build
python infrastructure/graph_service.py start
python infrastructure/graph_service.py run load --build artifacts/graph-demo/build --output artifacts/graph-demo/load
python infrastructure/graph_service.py readonly
python infrastructure/graph_service.py run verify --build artifacts/graph-demo/build
python infrastructure/graph_service.py run retrieve --build artifacts/graph-demo/build --output artifacts/graph-demo/packets
python infrastructure/graph_service.py run evaluate --build artifacts/graph-demo/build --output artifacts/graph-demo/retrieval-evaluation
python infrastructure/graph_service.py --image cybersoc-graph-runtime:local run preflight --build artifacts/graph-demo/build --packets artifacts/graph-demo/packets --output artifacts/graph-demo/preflight
python infrastructure/graph_service.py --image cybersoc-graph-runtime:local run investigate --build artifacts/graph-demo/build --packets artifacts/graph-demo/packets --output artifacts/graph-demo/run
python infrastructure/graph_service.py stop
```

`--case B0-LNX-VULN-001` peut restreindre retrieve/preflight/investigate.
`preflight` vérifie notamment le budget avec le tokenizer réel sans générer de décision.
Le modèle est lancé et arrêté par le runtime partagé. Un retrieval vide donne un
échec explicite d'investigation, sans basculement silencieux vers No-RAG.

Le profil Community local est sans authentification **uniquement dans un espace
réseau isolé**, sans port publié, HTTP désactivé. Les workers de retrieval rejoignent
cet espace ; les workers de génération utilisent leur propre réseau isolé.
Avant toute recherche, une tentative d'écriture annulée vérifie que le serveur
refuse réellement les écritures. Une simple indication READ du driver ne suffit pas.
Le lanceur ne supprime jamais le volume de données et ne touche qu'aux conteneurs
portant son label. Pour reprendre un volume conservé : `start`, puis `readonly` ;
ne pas refaire `load` sur une base déjà peuplée.

Pour un déploiement avec comptes, provisionner séparément l'ingestion et un lecteur
aux droits restreints, puis utiliser `python -m rag.graph.run ...` avec
`GRAPH_NEO4J_URI`, `GRAPH_NEO4J_USER`, `GRAPH_NEO4J_PASSWORD_FILE` (ou password env).
Le client accepte seulement les hôtes locaux explicitement autorisés. Ne pas
exposer le profil local sans authentification à un réseau de déploiement.

## Exporter et restaurer

Le format portable est le build scellé, pas un dump dépendant de la version interne
Neo4j. Il contient les propriétés, relations, textes et octets de référence,
les entrées normalisées, la configuration et un inventaire SHA-256 exact.
Conserver aussi la release source et ses notices pour une reconstruction depuis l'ETL.

```sh
python infrastructure/graph_service.py run export --build artifacts/graph-demo/build --output artifacts/graph-demo/export
python infrastructure/graph_service.py --name cybersoc-graph-restored --volume cybersoc-graph-restored-data start
python infrastructure/graph_service.py --name cybersoc-graph-restored --volume cybersoc-graph-restored-data run restore --build artifacts/graph-demo/export --output artifacts/graph-demo/restore-receipt
python infrastructure/graph_service.py --name cybersoc-graph-restored --volume cybersoc-graph-restored-data readonly
python infrastructure/graph_service.py --name cybersoc-graph-restored --volume cybersoc-graph-restored-data run verify --build artifacts/graph-demo/export
python infrastructure/graph_service.py --name cybersoc-graph-restored --volume cybersoc-graph-restored-data stop
```

Le chargement refuse une base non vide et compare ensuite chaque nœud, relation,
propriété et extrémité au build. En cas de chargement interrompu, garder le reçu
d'échec et recommencer dans un **nouveau volume** ; ne pas traiter une base partielle
comme valide. Les sorties sont exclusives et ne sont jamais écrasées.

## Vérifier et relire

```sh
docker compose run --rm -T dev ruff check --no-cache .
docker compose run --rm -T dev python -B -m unittest discover -s tests/knowledge_graph -v
docker compose run --rm -T dev python -B -m unittest discover -s tests/graph -v
```

Pour les tests sur Neo4j réel, suivre [tests/graph_live](../../tests/graph_live/README.md).
Inspecter `coverage.json`, les paquets de retrieval, puis `run/report.json` et
chaque `result.json`, `citations.json`, `trace.json`, `raw-output.json`,
`context.json`, `failure.json` éventuel. `freeze.json` contient les identités
du code effectivement exécuté, de l'image worker, du modèle, du prompt, des
données et de la configuration. Les propositions d'action restent désactivées
à l'exécution et soumises à la politique commune.

## Origine et limites

Base ontologique et validateur repris sélectivement du
[PR #91](https://github.com/CyberSOC-ai/cybersoc-ai/pull/91), révision
`13f04346b00ad62e845cabfa5d57a4156b62df82`. Son ancienne CI et ses journaux
n'ont pas été fusionnés. Le guide et l'archive `graph-rag-reference-code.tar.gz`
fournis par l'utilisateur ont servi de base de travail ; le déploiement, les
artefacts, l'orchestration et les extensions documentaires sont intégrés ici.

La première version utilise des extraits du début des documents et un classement
déterministe par parcours. La sélection lexicale des titres est limitée, notamment
sur les synonymes et le français. Les sources fournies déterminent la couverture ;
ni l'intégrité des citations ni la validité JSON ne prouvent la qualité SOC.
Le scope partagé doit être activé seulement pour des incidents d'un même
environnement attesté. Les sept scénarios synthétiques restent séparés par défaut.

La description d'incident est non fiable : ses termes peuvent orienter la recherche
lexicale même s'ils ne peuvent pas devenir du Cypher exécutable. Le classement a
été ajusté sur le jeu de développement. Voir [l'audit B0 et des traces](REVIEW_AUDIT.md)
pour la distinction entre absence de marqueurs explicites de labels et absence de
biais, qui n'est pas démontrée.
