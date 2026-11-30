# Rejeu Docker local — 30 novembre 2026

Le blocage du parcours local est levé. Docker Desktop a été démarré après avoir
constaté environ 62 Go libres sur F:. Les images, le fixture live, la release,
la génération et la restauration ont été exécutés dans Docker. Cela ne déclare
ni une CI GitHub verte, ni l'acceptation métier de #97, ni un accord d'Ahmed.

## Environnement et preuves

- Docker Desktop 4.96.0, Engine 29.9.1, Linux amd64 sous WSL2, 8 CPU et environ 8 Gio.
- Limites du lanceur : Neo4j 1536 Mio / 2 CPU ; worker 3 Gio / 2 CPU.
- Modèle/runtime/configurations inchangés : Qwen2.5-1.5B Q4_K_M et llama.cpp b11827.
- Révision de base : `58b8a58aa55ea046c75884a7d01c1360979c33b9`, travail non commité.
- Artefacts locaux : `artifacts/graph-review/docker-retry-20261130-01/`.

| Image | ID enregistré |
|---|---|
| `cybersoc-ai-dev:latest` | `sha256:4f438c2290e3f14a7d638f4befe371c5bb3ceabbd9db5c0c4f64335bd1584348` |
| `cybersoc-graph-runtime:local` | `sha256:f7b66960900265b39396f11ce0e705b7227ece19e4d116bcc31d51dafa7a30e7` |
| Neo4j 5.26.0 Community | `sha256:5a015e53de1895e7eee1574ae0325cf8c4b89587222778108c594bdd45a474b5` |

`commands.json` enregistre commandes, horaires, durées et codes de retour ;
`verification.json` rassemble les vérifications finales. Les dossiers `build`,
`load`, `packets`, `evaluation`, `preflight`, `investigate`, `export`, `restore-load`
conservent les preuves. Les runs d'inférence scellent leurs propres sources.
Les scripts locaux de validation sont copiés à côté des artefacts, hors Git.

## Parcours observé

| Étape | Résultat |
|---|---|
| Build dev et runtime, image Neo4j épinglée | Réussi |
| Ruff et suites hors ligne dans l'image dev | 205 tests réussis |
| Neo4j réel : fixture, requêtes, parcours, lecture seule | 5 tests réussis |
| Total logiciel | **210 tests réussis** |
| Build et chargement de `shared-dev-v1` | 21 documents, 83 nœuds, 31 relations |
| Vérification exacte et refus des écritures | Réussis |
| Retrieval et évaluation de développement | 7 incidents et 21 questions exécutés |
| Préflight Qwen | 7/7, sans génération |
| Investigations Qwen | 7 tentatives, 5 valides au contrat, 2 rejetées, aucun cas omis |
| Export puis restauration dans une base distincte | Même inventaire et même empreinte de build ; lecture seule vérifiée |
| Traces préflight + inférence | 14 valides, `mode=graph`, étapes retrieval puis inference |

Répartition des tests : contrats 20, évaluation 21, backend 21, normalizer 16,
Vector 14, runtime 14, No-RAG 38, schéma 22, Graph 39, Neo4j live 5.
Les quatre tests supplémentaires par rapport aux 206 historiques couvrent le
lanceur : sélection de fixture, valeur par défaut, refus d'arguments/chemins
invalides et transmission des sorties console.

Le fixture a été créé par Compose avec le montage d'artefacts en écriture. Les
étapes live utilisent le même lanceur et les mêmes tests que la CI, avec un nom,
un volume et un chemin neufs (`test --build …`) pour préserver les preuves déjà
présentes. Le chemin par défaut de la CI reste `artifacts/graph-live/build`.
Le scan de secrets GitHub et le workflow hébergé n'ont pas été exécutés ici.

Build/export SHA-256 du manifeste :
`8b703a8abb53ee01135d51a04922e1ae5626ee31b010f1557793bc8e07ebd222`.
Cette identité diffère de l'ancien build WSL ; les deux artefacts sont conservés,
sans prétendre à une reconstruction byte-identique entre les expériences.

## Défauts révélés et corrections

1. La première suite Graph Docker a échoué sur trois tests d'orchestration :
   ils demandaient Git alors que l'image dev n'en contient pas. Les tests utilisent
   maintenant une identité de lanceur synthétique contrôlée. Les vrais runs
   continuent de recevoir l'identité Git de l'hôte via `graph_service.py`.
2. Le lanceur ne transmettait pas un fixture de test alternatif. L'option
   `test --build` passe désormais `GRAPH_LIVE_BUILD`, avec refus des chemins hors
   `artifacts/` et des options inconnues. La valeur par défaut est conservée.
3. Sous Windows, les appels Docker avec `CREATE_NO_WINDOW` perdaient leur sortie
   héritée lorsqu'un script parent écrivait un log. Les handles stdout/stderr sont
   désormais explicites ; les appels capturés restent séparés. Les contrôles Graph
   et les cinq tests live ont été rejoués après correction, avec logs lisibles.

Les premiers logs vides et l'échec initial restent présents. Ils ne sont pas
remplacés par des journaux de succès fabriqués. Les reçus/artefacts des étapes
effectuées avant la correction console ont été vérifiés indépendamment.

## Résultats du modèle et limites

Run : `RUN-306cde32b15c400bbaf3117c60c1e9f7`, statut `completed_with_failures`.
ACCOUNT et GROUP proposent `source_ip="unknown"` et sont rejetés. ACCOUNT qualifie
encore de non autorisée une création avec approbation fournie : l'erreur sémantique
observée sous WSL demeure. Les cinq autres résultats passent les contrats ; leur
qualité SOC n'est pas déclarée acceptée. Aucune action n'a été exécutée.

La famille reste **lexical-seeded graph retrieval**, ajustée sur le développement,
et non Graph pur. Les conclusions de [l'audit B0](REVIEW_AUDIT.md) et les décisions
proposées dans [ADR-003](../../docs/adr/ADR-003.md) restent applicables.
Les conteneurs de cette revue ont été arrêtés/supprimés par le lanceur ; leurs
volumes et les preuves locales sont conservés. Aucun commit ni push n'a été effectué.
