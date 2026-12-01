# Audit de revue Graph RAG — 30 novembre 2026

Ce contrôle répond aux points de revue avant PR. Il ne vaut ni accord d'Ahmed,
ni acceptation #97, ni reproduction par un coéquipier. Les runs historiques restent
inchangés ; des modifications de code après ces runs nécessitent une nouvelle
validation avant publication.

## Docker et CI

**Actualisation après nouvelle tentative :** le moteur a redémarré après libération
d'espace ; le [parcours Docker local complet](DOCKER_REPLAY.md) a été rejoué et
vérifié. 210 tests passent, ainsi que le chargement, le retrieval, le préflight
et la restauration. Le run Qwen reste à 5/7 résultats valides au contrat. La CI
hébergée reste à faire. Le diagnostic ci-dessous conserve le premier blocage.

Nouvelle tentative de diagnostic : le client Docker 29.9.1 répond, mais aucun
serveur n'est accessible via `dockerDesktopLinuxEngine` dans le contexte
`desktop-linux`. F: dispose de 8 695 808 octets libres au contrôle. La construction,
le chargement, le gel, la recherche, l'inférence et la restauration Docker ne sont
donc pas rejoués. Les étapes CI live restent **non validées de bout en bout**.
Aucun volume utilisateur n'a été supprimé ni stockage Docker déplacé.

Le prérequis de rejeu local dispose désormais de preuves Docker. Avant publication,
conserver les logs/IDs d'images et les échecs, puis obtenir la CI hébergée sur la
révision effectivement proposée. Les tests WSL précédents ne la remplaçaient pas.

## Descriptions B0 : ce qui a été contrôlé

Release : `shared-dev-v1`, manifeste SHA-256
`8376256e0d5bfa6733fc6d045ffa42f23be779fe51a1d23a8fae0a79315ef88e`.

Les sept fichiers d'entrée ont été comparés octet par octet au ZIP source fourni,
puis à leurs SHA-256 dans `evaluation/cases.json`. Ils n'ont pas été réécrits pour
ce pipeline. Les descriptions ont été lues avec les sept revues d'évaluation.
Le contrôle automatique a cherché les identifiants DOC/REF, les techniques Txxxx,
les CWE, les marqueurs de verdict/gold et les chemins d'évaluation. Aucun de ces
marqueurs explicites n'a été trouvé, ni de critère de revue complet d'au moins
huit mots recopié tel quel. CVE-2025-26465 apparaît comme constat de détecteur dans
VULN ; ce n'est pas une réponse ajoutée par Graph RAG.

| Cas | Information présente dans la description | Limite de l'audit |
|---|---|---|
| ACCOUNT | Approbation, fenêtre, acteur, compte non interactif et sans groupe administratif | Le récit synthétique fournit déjà les critères d'autorisation attendus |
| FILE | Changement de `sshd_config`, détails et attribution absents | Le texte énumère les inconnues que la revue demande de conserver |
| SSH | Échecs répétés, même compte/peer, aucun succès dans la fenêtre | Contexte construit pour tester une hypothèse de guessing ; pas de label ATT&CK fourni |
| VULN | CVE, version non corrigée et `VerifyHostKeyDNS yes` | Indices forts de sélection documentaire et d'applicabilité ; sans preuve d'exploitation |
| GROUP | Ajout Administrators et recherche d'approbation sans résultat | Contexte oriente l'enquête, mais n'établit pas l'absence de toute autorisation |
| LOGON | Échecs suivis d'un succès, même compte/peer | Séquence explicite ; ni identité de l'opérateur ni malveillance prouvées |
| PS | Maintenance approuvée, script comparé et résultat observé | Contexte très informatif pour la conclusion attendue, sans validation indépendante |

**Conclusion limitée : aucune fuite explicite détectée dans ces vérifications.**
Cela ne prouve pas que les scénarios ont été conçus indépendamment de leur grille
d'évaluation. Les descriptions synthétiques, leurs réserves et les revues sont
sémantiquement proches et orientent à la fois le modèle et la sélection lexicale.
L'auteur des données et Ahmed doivent revoir cette séparation ; aucune affirmation
« zéro indice d'évaluation » ou « benchmark indépendant » n'est retenue.
Ne pas retirer discrètement ces observations des sept incidents : une modification
requiert une nouvelle release revue, utilisée par tous les modes comparés.

Le build et la génération n'importent pas les jugements. Pour les 14 contextes
historiques contrôlés (7 préflight, 7 inférence), `untrusted_incident` égale l'entrée
source, et les quatre clés du message sont `untrusted_incident`,
`fixed_proposal_policy`, `graph_evidence`, `required_output`. Cette vérification
structurelle complète, mais ne remplace pas, la revue sémantique ci-dessus.

## Traces réelles

Les 14 `trace.json` de `artifacts/graph-review/native-v5/{preflight,investigate}`
passent le schéma de trace et comportent, dans cet ordre :

```json
{"mode":"graph","steps":[{"step":1,"component":"retrieval"},{"step":2,"component":"inference"}]}
```

Cet extrait omet les autres champs ; ce n'est pas une trace complète à soumettre
au validateur. Les références de fichiers de chaque étape existent. Les sept
résultats d'inférence ont les mêmes `trace_id`, `incident_id` et mode que la trace.
Les cas ACCOUNT et GROUP ont une étape retrieval `ok`, puis inference `error` ;
les cinq autres ont `ok`/`ok`. Le préflight mesure le contexte sans génération.

Les tests d'orchestration contrôlent maintenant explicitement cet ordre, le mode,
les identifiants et les références sur un succès, ainsi que l'ordre et les statuts
sur une dépendance modèle manquante. La trace de retrieval représente le paquet
scellé réutilisé ; la génération ne prétend pas refaire la requête Neo4j.

## Périmètre et conditions d'acceptation

Les modifications de `rag/vector/data.py`, `.gitattributes` et des README racine,
`rag/`, `ai/runtime/` ont été sorties du diff #97 et sauvegardées en patchs séparés
pour revue d'Ahmed. Les quatre fichiers uniquement affectés par les fins de ligne
n'ont aucun diff de contenu et sont exclus de ces patchs. Leurs octets LF locaux
peuvent encore faire apparaître un statut Windows `M` ; ce n'est pas un changement
de modèle, de prompt ou de politique à commiter.

Conséquences : sous Windows, utiliser `python -X utf8` pour les commandes Graph
tant que la correction Vector n'est pas approuvée. Sans les règles LF proposées,
un checkout Windows peut convertir les configurations épinglées en CRLF : préparer
un checkout LF explicitement ou appliquer la PR de normalisation après validation.
Ne pas modifier les empreintes attendues pour masquer cette différence.

Le plan P0–P7 de la section 6 du guide fourni est une **proposition**, non une
décision d'équipe. La séparation en PR, le rebase effectif de #91 et la CI hébergée
nécessitent des commits publiés ; aucun n'est créé tant que l'utilisateur garde
la main sur les commits. Aucun second PR concurrent n'est ouvert par ce travail.

Le contrôle GitHub constate #95 clôturée et #97 ouverte par Ahmed. Il ne remplace
pas les preuves du handoff B0, l'ouverture opérationnelle de #97, les affectations,
les accords d'architecture/sécurité et la reproduction par une autre personne.
Voir [ADR-003](../../docs/adr/ADR-003.md) pour les deux décisions encore proposées.
