# Validation locale Graph RAG

Travail et validation : 29–30 novembre 2026 (Africa/Casablanca). Révision de départ :
`58b8a58aa55ea046c75884a7d01c1360979c33b9`, avec modifications non commitées.
Ce document distingue validation logicielle, retrieval et qualité des réponses.
Il ne vaut pas acceptation B0/R1 ni reproduction indépendante.

**Actualisation :** le [rejeu Docker local](DOCKER_REPLAY.md) du 30 novembre a
depuis passé : 210 tests, release et restauration vérifiées, 5/7 résultats Qwen
valides au contrat. Les limites Docker décrites plus bas sont historiques ; la
CI hébergée et les validations humaines restent distinctes.

Complément de revue : [audit Docker, descriptions B0 et traces](REVIEW_AUDIT.md).
Les observations ci-dessous concernent le code gelé dans les runs historiques,
avant la séparation ultérieure des modifications hors périmètre.

## Données et build

Release `shared-dev-v1`, manifeste SHA-256
`8376256e0d5bfa6733fc6d045ffa42f23be779fe51a1d23a8fae0a79315ef88e`.
Build final local : `artifacts/graph-review/build-v5`, ontologie 1.1.0,
stratégie `graph-entities-lexical-document-seeds-v4`. Empreinte du manifeste du build :
`548558ca4dcc322b1b7b4296e7c88c56a173d16e207fe37b5959de48fbaa5098`.

| Mesure | Observation |
|---|---:|
| Incidents normalisés | 7 |
| Documents de référence représentés | 21 / 21 |
| Nœuds | 83 |
| Relations | 31 |
| SourceRecord | 28 |
| Technique / CVE / CWE | 7 / 1 / 1 |
| Host / User / IPAddress | 7 / 7 / 4 |
| Relations MAPPED_TO ou HAS_VULNERABILITY dans cette release | 0 |
| Malware / ThreatIndicator dans cette release | 0 / 0 |

Les 31 relations comprennent 18 mentions d'entités, 9 sujets documentaires et
4 références documentaires. Les identifiants techniques sont explicites ; aucune
relation incident → technique/CVE n'a été inférée du descriptif. Les noms des sept
techniques utilisent le titre complet comme repli documenté. Les fichiers (4),
processus (2) et domaine (1) observés ne sont pas des nœuds de cette ontologie.

Les questions et jugements sous `evaluation/` ne sont pas indexés. L'évaluation
les charge séparément, sans transmettre les documents attendus au retriever.

## Environnement et limites de reproduction

Le premier essai Docker a rencontré une résolution de nom d'hôte incompatible
avec le réseau isolé ; le lanceur utilise désormais `--hostname localhost`.
Ensuite le disque F: hébergeant Docker est arrivé à environ 8 Mo libres et le
daemon a cessé de répondre. Aucun volume utilisateur n'a été supprimé pour
contourner ce blocage. Le parcours Docker complet doit être rejoué après avoir
rétabli de l'espace disque ; la CI réelle a été ajoutée mais n'est pas déclarée verte.

La validation alternative utilise Ubuntu 24.04 sous WSL sur C:, Python 3.12,
les dépendances exactes de `requirements.txt`, OpenJDK 21 et Neo4j Community 5.26.0.
Le serveur et le client sont lancés dans un espace réseau Linux privé avec
seulement loopback actif, HTTP désactivé et sans authentification. Le gel en
lecture seule est vérifié par tentative d'écriture annulée. L'archive officielle
Neo4j a été vérifiée :
`ad8ac3398606145502b8f489530bbd39333707ae4668156af16b6086b5b037d7`.
Java 21 est compatible avec Neo4j 5.26 selon les
[prérequis de l'éditeur](https://neo4j.com/docs/operations-manual/current/installation/requirements/).

## Résultats de validation

| Suite | Tests réussis |
|---|---:|
| Contrats | 20 |
| Évaluation | 21 |
| Backend | 21 |
| Normalizer | 16 |
| Vector | 14 |
| Runtime partagé | 14 |
| No-RAG | 38 |
| Schéma/sémantique du graphe | 22 |
| Pipeline Graph RAG hors ligne | 35 |
| Neo4j réel | 5 |
| **Total** | **206** |

Les suites existantes ont passé sous Linux avec les dépendances exactes. Un test
Graph initial comparait aussi les temps mesurés de requêtes ; il a échoué puis
a été corrigé pour comparer les résultats déterministes, hors durées. La suite
Graph finale passe (35 tests). Les logs sont sous `artifacts/graph-review/checks/`,
notamment `graph-final.txt` ; le premier rapport conserve l'échec initial.

Les cinq tests Neo4j finaux sont dans `artifacts/graph-review/native-v5/live-tests.txt` :
exécution de tous les templates Cypher, correspondance exacte du contenu,
parcours multirelation, bornes temporelles et exclusion de l'incident courant,
refus réel des écritures et contrôle du délai. Les notifications Neo4j sur les
types absents du petit fixture sont des avertissements, pas des preuves d'IOC.

Chargement des données communes : **83 nœuds, 31 relations**, vérifiés propriété
par propriété. Export puis restauration dans une seconde base vide : même
inventaire et même empreinte de build. Les reçus sont sous
`artifacts/graph-review/native-v5/{release-load,restore-load}`.

## Retrieval sur les données communes

Famille de comparaison #99/#100 : **lexical-seeded graph retrieval**, identifiant
`graph-entities-lexical-document-seeds-v4`. `mode=graph` est le nom du contrat,
pas une revendication de Graph pur ni du mode Hybrid Vector+Graph. Les termes de
la description non fiable orientent les seeds et peuvent biaiser la sélection.

Les sept incidents produisent chacun des preuves de contexte, sans erreur de
recherche. Les paquets scellés sont sous `artifacts/graph-review/native-v5/packets`.
Par exemple, l'incident de fichier retrouve d'abord `DOC-FIM`, la revue CVE
retrouve d'abord `DOC-CVE-2025-26465`, et le cas de logons retrouve les documents
des événements Windows 4625/4624.

Les 21 questions de développement ont été exécutées. Au moins une référence
positive connue apparaît dans les résultats des **18 questions ayant une réponse
connue**. Cela n'est pas un score de précision globale. Les métriques du harnais
commun restent explicites : précision@5 et rappel@5 non calculables (0/21 cas
éligibles, documents non jugés ou profondeur insuffisante) ; rang réciproque moyen
**1,0 sur 16/21 cas éligibles**, 5 exclus. Les jugements sont des brouillons de
développement. Les réponses attendues ne sont jamais passées au retriever.

La première passe a mis en évidence un défaut de priorité : des sujets atteints
depuis des titres sélectionnés étaient remontés avant les titres correspondants.
La stratégie v4 donne priorité aux références explicites, puis aux titres classés,
puis aux documents voisins. Un test indépendant de la release couvre cet ordre.
La correction et la mesure ont eu lieu sur le même jeu de développement : aucune
affirmation de généralisation à un jeu indépendant n'est faite.

## Génération réelle avec le modèle partagé

Runtime llama.cpp b11827 et Qwen2.5-1.5B-Instruct Q4_K_M, empreintes vérifiées
selon [le guide du runtime](../../ai/runtime/README.md). Configuration commune
inchangée : contexte 4096, entrée maximale 3072, sortie maximale 512, seed 42,
quatre threads CPU. Exécution native WSL, sans limite Docker de deux CPU ; les
durées ne constituent donc pas une comparaison de performance aux autres modes.

Le préflight final passe pour **7/7** cas : 2763 à 3070 tokens d'entrée,
2 à 3 preuves retenues par incident, sans tronquer un élément pour le faire entrer.
Il ne produit aucune décision de modèle.

Exécution réelle `RUN-5ceb49f3f83047e8bf4ad327f974fa28` : **7 tentatives,
5 résultats valides au contrat, 2 résultats d'erreur**, aucun cas omis.
Statut du run : `completed_with_failures`, exécution d'actions désactivée.
Artefacts : `artifacts/graph-review/native-v5/investigate/`.

| Incident | Résultat de validation | Citations acceptées |
|---|---|---:|
| B0-LNX-ACCOUNT-001 | Rejet de la proposition d'action | — |
| B0-LNX-FILE-001 | Contrat valide | 3 |
| B0-LNX-SSH-001 | Contrat valide | 2 |
| B0-LNX-VULN-001 | Contrat valide | 2 |
| B0-WIN-GROUP-001 | Rejet de la proposition d'action | — |
| B0-WIN-LOGON-001 | Contrat valide | 0 |
| B0-WIN-PS-001 | Contrat valide | 2 |

Les deux candidats rejetés proposent une action avec `source_ip="unknown"`.
La politique commune les refuse ; leurs sorties brutes sont conservées, sans
réparation silencieuse. Le candidat ACCOUNT qualifie aussi de non autorisée une
création de compte dont l'entrée fournissait une approbation concordante : c'est
une erreur du modèle, pas un résultat SOC accepté.

Les résumés acceptés sont souvent surtout descriptifs. LOGON ne cite aucune
référence, ce que le contrat autorise lorsque la réponse se limite aux observations.
Cette passe démontre le fonctionnement et les refus du pipeline, **pas une
qualité métier suffisante pour un usage autonome**. Une revue de la fidélité,
des omissions, des verdicts et de la pertinence des citations reste nécessaire.

`freeze.json` conserve code réellement exécuté, prompt, configuration, modèle et
empreintes du build/des paquets. `execution_image` est nul pour ce run natif ;
`native-v5/environment.txt` enregistre Python/JVM et les versions des dépendances.
Les scripts locaux exacts sont conservés à côté des artefacts de validation.

## Ce que les résultats ne prouvent pas

Une réponse au bon schéma et des citations résolubles ne prouvent pas que les
affirmations sont soutenues par les passages cités. Les sept cas restent un petit
jeu de développement synthétique. La sélection des titres et des extraits initiaux
peut manquer un passage pertinent ; les documents non jugés ne sont pas traités
comme négatifs. Les chaînes CTI des tests sont des fixtures logicielles, pas une
preuve de couverture de flux de renseignement réels.

Restent distincts : collecte CTI/historique (#96), intégration HTTP (#98), jeu
d'évaluation revu et comparaison commune (#99), revue humaine des réponses,
CI hébergée et reproduction par un autre membre de l'équipe.
