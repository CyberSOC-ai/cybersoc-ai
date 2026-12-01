# Tests Neo4j réels

Ces tests utilisent un lot logiciel synthétique, distinct des mesures sur la
release partagée. Ils vérifient les requêtes Cypher, le chargement exact, une
chaîne IOC → malware → technique et le refus serveur des écritures.
Préparer l'image dev et l'image Neo4j épinglée comme dans le
[guide Graph RAG](../../rag/graph/README.md).

Depuis la racine, créer le fixture avec les dépendances de `requirements.txt`
installées dans Python 3.12, ou utiliser le conteneur :

```sh
python -m tests.graph_live.make_fixture artifacts/graph-live/build
python infrastructure/graph_service.py --name cybersoc-graph-live --volume cybersoc-graph-live-data start
python infrastructure/graph_service.py --name cybersoc-graph-live --volume cybersoc-graph-live-data run load --build artifacts/graph-live/build --output artifacts/graph-live/load
python infrastructure/graph_service.py --name cybersoc-graph-live --volume cybersoc-graph-live-data readonly
python infrastructure/graph_service.py --name cybersoc-graph-live --volume cybersoc-graph-live-data test
python infrastructure/graph_service.py --name cybersoc-graph-live --volume cybersoc-graph-live-data stop
```

La CI crée le fixture dans l'image dev avec seulement `artifacts/` monté en écriture.
Choisir un nouveau volume et de nouveaux dossiers pour répéter le chargement.
Pour un fixture enregistré à un autre emplacement, passer le même chemin au
chargement et aux tests : `graph_service.py --name NOM --volume VOLUME test
--build artifacts/ma-revue/fixture-build`. Le chemin doit rester sous `artifacts/`.
Sans cette option, la CI conserve le chemin `artifacts/graph-live/build`.
Le lanceur conserve les volumes après arrêt.
