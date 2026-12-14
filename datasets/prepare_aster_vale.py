"""Prepare shared development records and the existing Vector release format."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen
import xml.etree.ElementTree as ET


DATASETS = Path(__file__).resolve().parent
BASELINE = DATASETS / "aster-vale-dev"
RELEASE_ID = "aster-vale-dev"
ATTACK_PATH = "data/mitre/enterprise-attack-v20.1.json"
ATTACK_NOTICE = "data/mitre/LICENSE.txt"
WAZUH_PATH = "data/wazuh/wazuh-v4.14.9.tar.gz"
ADVISORY_PATH = "references/openssh-release-9.9p2.txt"
CVE_PATH = "data/cve/CVE-2025-26465.json"
ATTACK_IDS = {"T1021", "T1021.004", "T1110", "T1110.001", "T1136", "T1136.001", "T1565", "T1565.001"}
RULE_IDS = {"550", "5760", "5902", "23504", "31101", "52505"}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def write(root, path, content):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8", newline="\n")
    return target


def write_json(root, path, value):
    return write(root, path, encode(value) + "\n")


def write_lines(root, path, rows):
    return write(root, path, "".join(encode(row) + "\n" for row in rows))


def verify_baseline():
    for line in (BASELINE / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        checksum, relative = line.split("  ", 1)
        if digest(BASELINE / relative) != checksum:
            raise ValueError(f"Development data checksum mismatch: {relative}")


def publisher_files(sources, download):
    registry = {row["path"]: row for row in load(BASELINE / "sources.lock.json")["files"]}
    required = [ATTACK_PATH, ATTACK_NOTICE, WAZUH_PATH, ADVISORY_PATH, CVE_PATH]
    for relative in required:
        entry = registry[relative]
        path = sources / relative
        if not path.is_file() and relative == CVE_PATH:
            cached = DATASETS / "releases/shared-dev-v1/knowledge/snapshots/DOC-CVE-2025-26465.source"
            if cached.is_file() and digest(cached) == entry["sha256"]:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(cached.read_bytes())
        if not path.is_file() and download:
            with urlopen(entry["url"], timeout=60) as response:
                content = response.read(entry["bytes"] + 1)
            if len(content) != entry["bytes"] or sha256(content).hexdigest() != entry["sha256"]:
                raise ValueError(f"Publisher bytes changed for {relative}; restore the pinned original")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        if not path.is_file() or path.stat().st_size != entry["bytes"] or digest(path) != entry["sha256"]:
            raise ValueError(f"Missing or changed publisher file: {path}")
    return registry


def attack_records(path):
    objects = load(path)["objects"]
    selected = {}
    for obj in objects:
        if obj["type"] != "attack-pattern" or obj.get("revoked") or obj.get("x_mitre_deprecated"):
            continue
        for reference in obj.get("external_references", []):
            if reference.get("source_name") == "mitre-attack" and reference.get("external_id") in ATTACK_IDS:
                selected[reference["external_id"]] = obj
    if selected.keys() != ATTACK_IDS:
        raise ValueError("Pinned ATT&CK subset is incomplete")
    ids = {obj["id"]: technique for technique, obj in selected.items()}
    relationships = [obj for obj in objects if obj["type"] == "relationship"
                     and obj["relationship_type"] == "subtechnique-of"
                     and obj["source_ref"] in ids and obj["target_ref"] in ids
                     and not obj.get("revoked") and not obj.get("x_mitre_deprecated")]
    if len(relationships) != 4:
        raise ValueError("Pinned ATT&CK relationships are incomplete")
    for technique, obj in sorted(selected.items()):
        relevant = [link for link in relationships if obj["id"] in (link["source_ref"], link["target_ref"])]
        links = "\n".join(
            f"{ids[link['source_ref']]} is a sub-technique of {ids[link['target_ref']]}."
            for link in relevant
        )
        yield technique, obj, relevant, links


def wazuh_records(path):
    available = {}
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            if not member.isfile() or "/ruleset/rules/" not in member.name or not member.name.endswith(".xml"):
                continue
            text = archive.extractfile(member).read().decode("utf-8")
            for match in re.finditer(r'<rule id="(\d+)"[^>]*>.*?</rule>', text, re.S):
                if match[1] not in RULE_IDS:
                    continue
                if match[1] in available:
                    raise ValueError(f"Duplicate Wazuh rule: {match[1]}")
                rule = ET.fromstring(match[0])
                available[match[1]] = (member.name, match[0], rule.findtext("description"))
    if available.keys() != RULE_IDS:
        raise ValueError("Pinned Wazuh rule subset is incomplete")
    return sorted(available.items())


class Corpus:
    def __init__(self, output):
        self.output = output
        self.sources = []
        self.records = []
        self.graph = []
        self.ids = set()

    def add(self, doc, title, url, content, snapshot, kind, provenance, *, payload=None, notices=()):
        if doc in self.ids:
            raise ValueError(f"Duplicate document ID: {doc}")
        self.ids.add(doc)
        source_path = f"knowledge/snapshots/{doc}.source"
        text_path = f"knowledge/text/{doc}.txt"
        source = write(self.output, source_path, snapshot)
        text = write(self.output, text_path, content)
        self.sources.append({
            "document_id": doc, "title": title, "source_url": url,
            "snapshot": source_path, "snapshot_sha256": digest(source),
            "text": text_path, "text_sha256": digest(text),
            "usage": {"status": "local_development", "notices": list(notices)},
            "upstream_metadata": provenance,
        })
        self.records.append({"document_id": doc, "title": title, "source_url": url, "content": content})
        self.graph.append({"record_id": doc, "kind": kind, "source_url": url,
                           "snapshot": source_path, "snapshot_sha256": digest(source),
                           "provenance": provenance, "payload": payload})

    def seal(self):
        write_lines(self.output, "knowledge/records.jsonl", self.records)
        write_json(self.output, "knowledge/sources.json", self.sources)
        write_lines(self.output, "knowledge/graph-records.jsonl", self.graph)


def prepare_corpus(output, sources, registry):
    corpus = Corpus(output)
    company = load(BASELINE / "enterprise/retrieval-inputs.json")
    for relative in company["table_files"]:
        path = BASELINE / relative
        table = path.stem
        for data in load(path) if path.suffix == ".json" else read_lines(path):
            doc = data.get("record_id") or data.get("principal_id") or f"UNIT-{data['unit'].upper()}"
            text = "\n".join(f"{key}: {value if isinstance(value, str) else encode(value)}"
                             for key, value in sorted(data.items())) + "\n"
            corpus.add(doc, f"{table.replace('_', ' ').title()} {doc}",
                       f"https://aster-vale.example/records/{doc}", text, encode(data) + "\n", table,
                       {"table": relative, "table_sha256": digest(path), "available_at": data.get("available_at")},
                       payload=data)
    mitre_notice = "knowledge/notices/MITRE-ATTACK-20.1-LICENSE.txt"
    wazuh_notice = "knowledge/notices/WAZUH-4.14.9-LICENSE.txt"
    write(output, mitre_notice, (sources / ATTACK_NOTICE).read_bytes())
    with tarfile.open(sources / WAZUH_PATH, "r:gz") as archive:
        write(output, wazuh_notice, archive.extractfile("wazuh-4.14.9/LICENSE").read())
    for technique, obj, links, link_text in attack_records(sources / ATTACK_PATH):
        payload = {"object": obj, "relationships": links}
        title = f"{technique} {obj['name']}"
        text = f"{title}\n\n{obj['description']}\n\n{link_text}\n"
        corpus.add(f"DOC-ATTACK-{technique}", title, registry[ATTACK_PATH]["url"], text,
                   encode(payload) + "\n", "attack_stix", registry[ATTACK_PATH],
                   payload=payload, notices=[mitre_notice])
    for rule_id, (path, xml, description) in wazuh_records(sources / WAZUH_PATH):
        title = f"Wazuh rule {rule_id}: {description}"
        repo_path = path.split("/", 1)[1]
        corpus.add(f"DOC-WAZUH-{rule_id}", title,
                   f"https://github.com/wazuh/wazuh/blob/v4.14.9/{repo_path}",
                   f"{title}\n\n{xml}\n", xml, "wazuh_rule",
                   {**registry[WAZUH_PATH], "archive_member": path}, payload={"xml": xml},
                   notices=[wazuh_notice])
    advisory = (sources / ADVISORY_PATH).read_bytes()
    corpus.add("DOC-OPENSSH-9.9P2", "OpenSSH 9.9p2 release notes", registry[ADVISORY_PATH]["url"],
               advisory.decode("utf-8"), advisory, "advisory", registry[ADVISORY_PATH])
    cve = (sources / CVE_PATH).read_bytes()
    record = json.loads(cve)
    corpus.add("DOC-CVE-2025-26465", "CVE-2025-26465", registry[CVE_PATH]["url"],
               json.dumps(record, indent=2, ensure_ascii=False) + "\n", cve, "cve", registry[CVE_PATH],
               payload=record)
    corpus.seal()
    return corpus


def prepare_cases(output, corpus):
    incidents = {item["incident_id"]: item for item in read_lines(BASELINE / "incidents.jsonl")}
    model_inputs = {item["incident_id"]: item["input"] for item in read_lines(BASELINE / "model-inputs.jsonl")}
    cases = read_lines(BASELINE / "evaluation/cases.jsonl")
    queries, judgments = [], []
    if len(incidents) != 24 or set(incidents) != set(model_inputs):
        raise ValueError("Development incident inventory mismatch")
    for case in cases:
        iid = case["incident_id"]
        if case["candidate_split"] != "dev":
            raise ValueError("Found a non-development case")
        write_json(output, f"incidents/inputs/{iid}.json", incidents[iid])
        query_id = case["case_id"]
        query = f"{case['question']}\nDecision cutoff: {case['decision_at']}\n{model_inputs[iid]['description']}"
        queries.append({"query_id": query_id, "question": query})
        expected = list(case["enterprise_evidence_ids"])
        if case["public_evidence_files"]:
            expected.append("DOC-OPENSSH-9.9P2")
        if set(expected) - corpus.ids:
            raise ValueError(f"Unknown evidence ID: {query_id}")
        answerable = case["expected_verdict"] != "undetermined"
        judgments.append({"query_id": query_id, "answerability": "answerable" if answerable else "unanswerable",
                          "expected_supporting_documents": expected if answerable else [],
                          "partial_context_documents": [] if answerable else expected,
                          "reviewed_non_answering_documents": [], "review_status": "author_draft"})
    write_lines(output, "incidents/model-inputs.jsonl", read_lines(BASELINE / "model-inputs.jsonl"))
    write_json(output, "incidents/retrieval-queries.json", queries)
    write_json(output, "evaluation/queries.json", queries)
    write_json(output, "evaluation/judgments.json", judgments)
    write_lines(output, "evaluation/cases.jsonl", cases)
    return len(incidents)


def build_release(root, sources, registry):
    release = root / "release"
    corpus = prepare_corpus(release, sources, registry)
    cases = prepare_cases(release, corpus)
    config = load(DATASETS.parent / "rag/vector/config.json")
    assets = [{"path": path.relative_to(release).as_posix(), "sha256": digest(path), "bytes": path.stat().st_size}
              for path in sorted(release.rglob("*")) if path.is_file()]
    manifest = write_json(release, "manifest.json", {
        "release_id": RELEASE_ID, "release_schema_version": "1.0", "status": "development",
        "source_lock_sha256": digest(BASELINE / "sources.lock.json"), "assets": assets,
        "counts": {"incidents": cases, "documents": len(corpus.ids)},
    })
    config.update(configuration_id=RELEASE_ID, release_id=RELEASE_ID, release_manifest_sha256=digest(manifest))
    write_json(root, "vector-config.json", config)
    print(f"Prepared {cases} development incidents and {len(corpus.ids)} shared documents")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, default=DATASETS / "staging/soc-rag-source-01")
    parser.add_argument("--download-missing", action="store_true", help="Fetch only publisher files used by the preparer")
    parser.add_argument("--output", type=Path, required=True, help="New directory for the prepared release and config")
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error("--output must be a new directory")
    verify_baseline()
    registry = publisher_files(args.sources, args.download_missing)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="aster-vale-", dir=args.output.parent) as temp:
        staging = Path(temp) / "bundle"
        build_release(staging, args.sources, registry)
        staging.rename(args.output)


if __name__ == "__main__":
    main()
