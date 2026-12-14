# Aster Vale development baseline

The branch packages 24 development cases and their fictional enterprise records in
`datasets/aster-vale-dev/`. The 36 provisional test cases stay in local staging for independent
review. The publisher lock records original file URLs, versions and SHA-256 values. Keep the large
publisher files and all build outputs local. [Original release workflow](README.md)

## Prepare shared development inputs

From the repository root, use the verified local publisher files or add `--download-missing`
to acquire just the files required for preparation. If a publisher file has changed, restore
the expected original and check its hash. The CVE original can also be restored from
`shared-dev-v1`. [Restore shared-dev-v1](SHARED_DEV_V1.md)

```sh
python3 -B datasets/prepare_aster_vale.py \
  --sources datasets/staging/soc-rag-source-01 \
  --output artifacts/aster-vale-dev-01
```

The command makes a release and a matching Vector config. It writes a text projection and a
structured projection with the same 167 document IDs. It preserves the ATT&CK relationship data,
selected Wazuh rule XML, and snapshot provenance in the structured records. The preparer writes
neither embeddings nor graph storage. Checksum failures stop preparation before indexing.

| Use | Prepared path under `artifacts/aster-vale-dev-01/` |
|---|---|
| Vector | `vector-config.json` and `release/knowledge/records.jsonl` |
| Graph | `release/knowledge/graph-records.jsonl` and the referenced source snapshots |
| Both | `release/incidents/model-inputs.jsonl` and `release/incidents/retrieval-queries.json` |
| Evaluation only | `release/evaluation/` |

The Graph reader can follow native ID fields in the compound records, such as `asset_id`,
`session_id` and `authorization_request_id`. ATT&CK links in graph records preserve the same
parent-child information already present in the Vector text. Keep evidence citations on
`record_id` or `document_id`. Do not index incident envelopes, retrieval questions or judgments.

## First Vector retrieval run

Use the existing launcher with its verified local model and images. Start with the supplied
questions, which keep the asset and incident observations visible for record-oriented retrieval.
[Vector runtime prerequisites](../rag/vector/README.md#runtime-images)

```bash
aster_vale_release=artifacts/aster-vale-dev-01/release
aster_vale_config=artifacts/aster-vale-dev-01/vector-config.json

bash infrastructure/run-vector.sh start
bash infrastructure/run-vector.sh build \
  --release "$aster_vale_release" --config "$aster_vale_config" \
  --output /artifacts/aster-vale-dev-build-01
bash infrastructure/run-vector.sh publish \
  --config "$aster_vale_config" --build /artifacts/aster-vale-dev-build-01 \
  --output /artifacts/aster-vale-dev-receipt-01.json
bash infrastructure/run-vector.sh evaluate \
  --release "$aster_vale_release" --config "$aster_vale_config" \
  --build /artifacts/aster-vale-dev-build-01 --receipt /artifacts/aster-vale-dev-receipt-01.json \
  --output /artifacts/aster-vale-dev-review-01.json
bash infrastructure/run-vector.sh stop
```

The 24 cases support development retrieval checks. The evaluator uses draft evidence judgments.
For Graph parity, use the same query text, document IDs, model-facing fields, and evidence cutoff.
The current Vector evaluator does not enforce per-case time filtering. The live investigation
runner still uses its existing incident-to-query and prompt paths. Use the exported shared
queries and projections when comparing the two pipelines. No services, embeddings or graphs
are created by data preparation.

## Local publisher source collection

The source collection is at `datasets/staging/soc-rag-source-01/`. It holds complete
publisher files in their original format. Its manifest SHA-256 is
`eeda6bef7e62dd3574ac18fed9901dfddd68c47f8dfb1962ea24432637a51b4c`.

| Folder | Contents |
|---|---|
| `data/mitre/` | Complete Enterprise ATT&CK 20.1 STIX JSON and publisher license |
| `data/wazuh/` | Complete Wazuh 4.14.9 source archive as downloaded |
| `data/cve/` | Complete original JSON response for CVE-2025-26465 |
| `references/` | Original Ubuntu and OpenBSD HTML, and OpenSSH release notes in the publisher's native plain-text format |

The manifest records the source URLs, revisions, original acquisition timestamps, file
sizes, and hashes. The CVE JSON and three reference files were copied byte-for-byte from
verified `shared-dev-v1` snapshots. The other three files came from the public downloads
for this work. The full ATT&CK and Wazuh files were parsed to check their expected
structure. These are local sources. Sharing eligibility requires separate review.
[ATT&CK 20.1 release](https://github.com/mitre-attack/attack-stix-data/releases/tag/v20.1) ·
[Wazuh 4.14.9 release](https://github.com/wazuh/wazuh/releases/tag/v4.14.9)

```sh
(cd datasets/staging/soc-rag-source-01 && sha256sum --strict --check SHA256SUMS)
```

Any later selection, extraction, chunking, or graph conversion belongs in a separate
build output. Keep transformation provenance tied to the source file and native record ID.

## Aster Vale Distribution draft

Local staging at `datasets/staging/aster-vale-01/` contains a fictional wholesale distributor,
60 directly authored incident-v1 observations, and 289 operational and reference records.
The manifest SHA-256 is `bab32767b90f8a3a6df220d1a78f1ca67fff90dc9dec1e9fc97d16e443c214fc`. Six named directory entries and ten operating units
sit alongside the asset, network, application, session, change, event, and software tables.

- `incidents/inputs/` keeps the v1 interchange envelopes and their provenance. These observations
  derive from the archived alert facts. Vulnerability inputs retain the CVE, package version and
  detector finding status. Source logs and event identity remain available for tracing evidence.
- `incidents/model-inputs.jsonl` is the proposed shared model view. Only each row's `input` object
  belongs in a prompt. Its timestamp, description, severity, and entities contain observations.
  The enclosing incident ID is a join key for the runner and evaluator.
- `enterprise/` stores the company records in JSONL tables, including timed authorization
  decisions, sessions, observed events, and configuration and inventory captures. The previous
  authorization windows on the same assets provide background records. Follow
  `enterprise/retrieval-inputs.json` for the table allowlist and the pinned public collection.
- `evaluation/cases.jsonl` stores the triage question, decision time, candidate split, expected
  result, and evidence IDs. A rejected request joined to an observed operation supports that
  it fell outside documented authorization. Incident attribution and compromise are separate
  questions. The vulnerability cases ask about effective exposure, including inventory and
  configuration as of the decision time.

```sh
(cd datasets/staging/aster-vale-01 && sha256sum --strict --check --quiet SHA256SUMS)
```

An offline verifier reproduced 42 draft decisive outcomes from the enterprise evidence and
found the intended gap in 18 cases. It checked the schema, model projection, source manifest,
asset scope, sessions, request windows, and evidence cutoff. The 24 development cases and 36
test candidates still share rule patterns. A reviewer should verify scenario independence
and evidence coverage before freezing. Existing runtimes still need explicit integration to
use the new model projection, common evidence tables, and decision-time filtering.

## Earlier investigation draft

The earlier investigation draft contains 60 hand-authored Wazuh-style alerts across authentication, identity and access, file integrity, system and services, web applications, and vulnerability findings. Each family has four development cases and six provisional test cases. Each alert has an incident-v1 input, a retrieval question, and an evaluator-only draft judgment. The synthetic incidents use a fictional December 2026 timeline.

The draft is archived locally at `artifacts/data-drafts/soc-rag-baseline-01/`. Its current manifest SHA-256 is `61686481c98ade62e514428608048fb27c5289a2c00abf67d01696987a460b6e`. Follow the existing release workflow after review. [Data release workflow](README.md)

### Draft layout

- `alerts/raw/` holds one JSONL file per family. `incidents/inputs/` holds the normalized inputs. The raw records carry native field names. The normalized audit records retain the contract's synthetic ingestion kind.
- `knowledge/` holds 19 public reference records and 105 fictional enterprise records, with shared document IDs, original snapshots, readable text, and source notices. The fictional records include both directly matching observations and asset lookups that connect hostnames to operations records.
- `evaluation/` holds case membership, answerability and expected evidence, an authoring inventory, and a blank reviewer worksheet. The evaluator can distinguish essential support from partial context. Unlisted sources are unjudged.
- `references/acquisition.json` records public acquisition URLs and upstream hashes. It includes a Wazuh vulnerability documentation snapshot for format review outside the retrieval corpus.

Wazuh 4.14.9 rule XML grounds all six rule IDs. The six rules are 5760, 5902, 550, 52505, 31101, and 23504. Local genuine SSH exports ground the authentication envelope. Alert JSON is authored and has been checked through the normalizer. Native decoder replay remains unverified. [Pinned Wazuh ruleset](https://github.com/wazuh/wazuh/tree/v4.14.9/ruleset) · [Local lab capture report](../infrastructure/soc-lab/S1-T05-RESULTS.md)

MITRE ATT&CK 20.1 provides eight technique and sub-technique records and four parent links. The local package preserves selected STIX objects and the MITRE notice. The readable projection describes the links as text so both Vector and Graph can use the same relation evidence. Five references from `shared-dev-v1` were reused after verifying their original hashes. They include the OpenSSH advisory and CVE record used by the vulnerability cases. [Pinned ATT&CK release](https://github.com/mitre-attack/attack-stix-data/releases/tag/v20.1) · [Predecessor sources](SHARED_DEV_V1.md)

### Draft verification

Run this from the repository root. It checks the complete asset inventory, then loads the evidence and incidents through Vector's existing offline loaders.

```sh
(cd artifacts/data-drafts/soc-rag-baseline-01 && sha256sum --quiet --check SHA256SUMS)
python3 -B - <<'PY'
from pathlib import Path
from rag.vector.data import configuration, corpus, digest, incidents

root = Path("artifacts/data-drafts/soc-rag-baseline-01")
cfg = configuration()
cfg.update(
    release_id="soc-rag-baseline-01",
    release_manifest_sha256=digest(root / "manifest.json"),
)
assert len(corpus(root, cfg)) == 124
assert len(incidents(root, cfg)[0]) == 60
PY
```

All 60 raw alerts were normalized both directly and under an OpenSearch-style `_source` wrapper, with equality checked per pair. The assembly checks stable and unique IDs, references, per-family split counts, and whether cited fictional records were available by the declared decision time.

### Review before benchmark use

Have a reviewer answer each case from the incident and eligible evidence before looking at the draft judgment. Review required facts, minimal evidence and alternate support, family templates, and source reuse permissions. Check for cues from host roles, date, rule and evidence-record patterns. Record disagreements and any cases that should move into development.

The package uses one rule per family. For vulnerability it uses one CVE and tests **effective exposure on a host**, which includes configuration. A seemingly stale inventory alert, a disabled option, and confirmed exploitation are separate conclusions. The provisional test subset shares alert patterns with development. Review independence and diversify patterns before freezing a test set. The current Vector evaluator reads the entire query file, so a formal comparison needs explicit split selection, decision-time filtering, and the same model-facing projection in both pipelines. The stored incident includes provenance metadata because that is part of the current contract.

This is an author-reviewed staging candidate. The test split, labels, and redistribution status remain pending independent review. No indexes or model results are included.
