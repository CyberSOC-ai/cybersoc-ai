"""Allowlisted, argument-validated investigation tools shared by agent workflows.

Tools only read evidence. None of them approves, dispatches or executes a
response action. Every result is validated against the shared v1 evidence
contract before an agent can see it, and failures are sanitized.
"""

from copy import deepcopy
from dataclasses import dataclass
import ipaddress
import json
from pathlib import Path
import re
import time
from typing import Callable

from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[1]
TOOL_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
ROLES = ("rag", "knowledge_graph", "threat_intelligence")
ERROR_CODES = ("validation_error", "permission_denied", "dependency_unavailable",
               "timeout", "invalid_output")


class ToolError(Exception):
    """Sanitized tool failure; the message never contains tool output or inputs."""

    def __init__(self, code, message, *, retryable=False):
        if code not in ERROR_CODES:
            raise ValueError("Unknown tool error code")
        super().__init__(message)
        self.code, self.message, self.retryable = code, message, retryable

    def as_error(self):
        return {"code": self.code, "message": self.message, "retryable": self.retryable}


@dataclass(frozen=True)
class Tool:
    """One read-only capability. `run(arguments, incident, deadline)` returns evidence."""

    name: str
    description: str
    arguments: dict
    role: str
    run: Callable[[dict, dict, float], list]


def evidence_validator(root=ROOT):
    """Validator for one shared-contract evidence item (common.schema.json#/$defs/evidence)."""
    def reject(uri):
        raise ValueError("Unregistered schema reference")

    schemas = [json.loads(p.read_text(encoding="utf-8"))
               for p in (Path(root) / "backend/contracts/v1").glob("*.schema.json")]
    registry = Registry(retrieve=reject).with_resources(
        (s["$id"], Resource.from_contents(s)) for s in schemas)
    common = next(s["$id"] for s in schemas if s["$id"].endswith("/common.schema.json"))
    return Draft202012Validator({"$ref": common + "#/$defs/evidence"}, registry=registry)


class ToolRegistry:
    """The only path from an agent to a tool: allowlist, schema, deadline, output contract."""

    def __init__(self, tools, *, max_results=5, root=ROOT):
        if not tools or not 1 <= max_results <= 20:
            raise ValueError("Invalid tool registry configuration")
        self.tools, self.max_results = {}, max_results
        for tool in tools:
            if (not TOOL_NAME.fullmatch(tool.name) or tool.name in self.tools
                    or tool.role not in ROLES or not tool.description
                    or tool.arguments.get("type") != "object"
                    or tool.arguments.get("additionalProperties") is not False):
                raise ValueError("Tools need unique names, a known role and closed arguments")
            Draft202012Validator.check_schema(tool.arguments)
            self.tools[tool.name] = tool
        self.check_evidence = evidence_validator(root)

    def __iter__(self):
        return iter(self.tools.values())

    def catalog(self):
        return [{"name": t.name, "description": t.description, "arguments": t.arguments}
                for t in self.tools.values()]

    def call(self, name, arguments, incident, deadline):
        tool = self.tools.get(name)
        if tool is None:
            raise ToolError("permission_denied", "Tool is not allowlisted.")
        try:
            Draft202012Validator(tool.arguments).validate(arguments)
        except ValidationError as exc:
            raise ToolError("validation_error", "Tool arguments are invalid.") from exc
        if time.monotonic() >= deadline:
            raise ToolError("timeout", "Investigation deadline exceeded.", retryable=True)
        try:
            evidence = tool.run(deepcopy(arguments), deepcopy(incident), deadline)
        except ToolError:
            raise
        except (OSError, TimeoutError) as exc:
            raise ToolError("dependency_unavailable", "Tool dependency is unavailable.",
                            retryable=True) from exc
        except Exception as exc:
            raise ToolError("dependency_unavailable", "Tool dependency failed.") from exc
        if time.monotonic() >= deadline:
            raise ToolError("timeout", "Investigation deadline exceeded.", retryable=True)
        if not isinstance(evidence, list) or len(evidence) > self.max_results:
            raise ToolError("invalid_output", "Tool returned an invalid evidence list.")
        for item in evidence:
            if not self.check_evidence.is_valid(item):
                raise ToolError("invalid_output", "Tool returned evidence outside the contract.")
        if len({item["evidence_id"] for item in evidence}) != len(evidence):
            raise ToolError("invalid_output", "Tool returned duplicate evidence.")
        return evidence


def observed_entity(incident, kind, value):
    """Arguments must refer to an entity the incident actually contains."""
    values = {e["value"] for e in incident["entities"] if e["type"] == kind}
    if kind == "ip":
        try:
            value = str(ipaddress.ip_address(value))
        except ValueError as exc:
            raise ToolError("validation_error", "Tool arguments are invalid.") from exc
        values = {str(ipaddress.ip_address(v)) for v in values}
    if value not in values:
        raise ToolError("permission_denied", "Tool target is not an observed incident entity.")
    return value


def vector_search_tool(retriever, release_id, *, sources=("mitre_attack", "cve", "cwe", "playbook")):
    """Adapter over rag.vector.retrieval.Retriever.search (the B0 Vector RAG retriever)."""
    arguments = {"type": "object", "properties": {
        "query": {"type": "string", "minLength": 3, "maxLength": 500},
        "sources": {"type": "array", "items": {"enum": list(sources)},
                    "uniqueItems": True, "maxItems": len(sources)}},
        "required": ["query"], "additionalProperties": False}

    def run(args, incident, deadline):
        packet = retriever.search(args["query"], sources=tuple(args.get("sources", ())))
        return [{"evidence_id": e["chunk_id"], "source": e["source"],
                 "source_record_id": e["document_id"],
                 "snapshot_ref": release_id + ":sha256:" + e["snapshot_sha256"],
                 "content": e["content"], "score": e["score"], "score_kind": "cosine",
                 "retrieval_method": "vector"} for e in packet["evidence"]]

    return Tool("vector_search", "Semantic search over the approved ATT&CK, CVE, CWE and "
                "playbook knowledge release. Describe observed behaviour in technical terms.",
                arguments, "rag", run)


def graph_neighbors_tool(query):
    """Interface for the Graph RAG service (#97). `query(entity_type, value, max_hops, deadline)`."""
    arguments = {"type": "object", "properties": {
        "entity_type": {"enum": ["host", "ip", "user"]},
        "value": {"type": "string", "minLength": 1, "maxLength": 256},
        "max_hops": {"type": "integer", "minimum": 1, "maximum": 2}},
        "required": ["entity_type", "value", "max_hops"], "additionalProperties": False}

    def run(args, incident, deadline):
        value = observed_entity(incident, args["entity_type"], args["value"])
        return query(args["entity_type"], value, args["max_hops"], deadline)

    return Tool("graph_neighbors", "Knowledge-graph relationships around one observed host, "
                "IP or user from the incident.", arguments, "knowledge_graph", run)


def ioc_lookup_tool(lookup):
    """Interface for threat-intelligence lookup (#96). `lookup(value, deadline)`."""
    arguments = {"type": "object", "properties": {
        "value": {"type": "string", "minLength": 1, "maxLength": 256}},
        "required": ["value"], "additionalProperties": False}

    def run(args, incident, deadline):
        value = observed_entity(incident, "ip", args["value"])
        return lookup(value, deadline)

    return Tool("ioc_lookup", "Threat-intelligence indicator lookup for one observed IP "
                "address from the incident.", arguments, "threat_intelligence", run)
