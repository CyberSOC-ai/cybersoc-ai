"""Offline single-agent tests: scripted model output and fake tools, no model or index.

Successful runs here prove control flow, validation and tracing only, not
investigation quality. Real-model evidence is recorded separately.
"""

from copy import deepcopy
import json
from pathlib import Path
import time
import unittest

from agents.single_agent import SingleAgent, planner_schema
from agents.tools import Tool, ToolError, ToolRegistry, ioc_lookup_tool, vector_search_tool
from ai.runtime.contracts import RunnerTimeout, RunnerUnavailable, contract_validators
from ai.runtime.policy import incident_policy

ROOT = Path(__file__).resolve().parents[2]
INCIDENT = json.loads((ROOT / "backend/contracts/v1/examples/incident.json").read_text(encoding="utf-8"))
BASE_POLICY = json.loads((ROOT / "ai/runtime/configs/shared-dev-v1-policy.json").read_text(encoding="utf-8"))
POLICY = incident_policy(BASE_POLICY, INCIDENT, {"assets": []})
VERSIONS = {"model": "test-only", "prompt": "test-only", "dataset": "test-only",
            "configuration": "test-only", "commit": "a" * 40}
CHECKS = contract_validators(ROOT)


def chunk(n, source="mitre_attack", document="T1110"):
    return {"chunk_id": f"shared-dev-v1:{document}:{n}", "source": source, "document_id": document,
            "content": f"Brute force passage {n}: adversaries guess passwords repeatedly.",
            "snapshot_sha256": "b" * 64, "score": 0.8}


class FakeRetriever:
    def __init__(self, results=None, error=None):
        self.results, self.error, self.queries = results, error, []

    def search(self, query, *, sources=()):
        self.queries.append((query, sources))
        if self.error:
            raise self.error
        return {"evidence": deepcopy(self.results if self.results is not None else [chunk(len(self.queries))])}


class ScriptedGenerator:
    """Returns queued outputs; a callable entry computes output from the messages."""

    def __init__(self, *outputs):
        self.outputs, self.calls = list(outputs), []

    def generate(self, messages, schema, deadline):
        self.calls.append({"messages": messages, "schema": schema})
        item = self.outputs.pop(0)
        if isinstance(item, Exception):
            raise item
        if callable(item):
            item = item(messages)
        return (item if isinstance(item, str) else json.dumps(item)), {"output_tokens": 1}


def search(query, reason="Check brute-force technique context."):
    return {"reason": reason, "action": "call_tool", "tool": "vector_search", "arguments": {"query": query}}


FINISH = {"reason": "Enough evidence.", "action": "finish"}


def decision(citations=(), **changes):
    value = {"summary": "Repeated SSH authentication failures from one source; brute force is a hypothesis.",
             "triage_verdict": "undetermined", "risk_level": "medium", "mitre_techniques": ["T1110"],
             "recommended_actions": [], "citation_ids": list(citations)}
    value.update(changes)
    return value


def agent(generator, retriever=None, **options):
    registry = ToolRegistry([vector_search_tool(retriever or FakeRetriever(), "shared-dev-v1")])
    return SingleAgent(generator, registry, VERSIONS, **options)


class SingleAgentTests(unittest.TestCase):
    def assert_trace(self, outcome, status):
        CHECKS["trace"].validate(outcome.trace)
        self.assertEqual(outcome.trace["workflow"], "single_agent")
        self.assertEqual(outcome.trace["status"], status)
        for step in outcome.trace["steps"]:
            self.assertIn(step["input_ref"], outcome.records)
            if step["status"] == "ok":
                self.assertIn(step["output_ref"], outcome.records)

    def test_tool_then_cited_decision(self):
        generator = ScriptedGenerator(search("SSH password brute force"), FINISH, decision(["R1"]))
        retriever = FakeRetriever()
        outcome = agent(generator, retriever).investigate(INCIDENT, POLICY)
        self.assertIsNone(outcome.error)
        CHECKS["investigation-result"].validate(outcome.result)
        self.assertEqual(outcome.result["mode"], "vector")
        self.assertEqual(outcome.result["trace_id"], outcome.trace["trace_id"])
        self.assertEqual([e["evidence_id"] for e in outcome.result["evidence"]], ["shared-dev-v1:T1110:1"])
        self.assertTrue(outcome.result["summary"].endswith("[shared-dev-v1:T1110:1]"))
        self.assertEqual(retriever.queries, [("SSH password brute force", ())])
        self.assertEqual([(s["component"], s.get("tool")) for s in outcome.trace["steps"]],
                         [("agent", None), ("retrieval", "vector_search"), ("agent", None), ("agent", None)])
        self.assert_trace(outcome, "ok")
        self.assertEqual(len(outcome.measurements), 3)

    def test_decision_uses_vector_prompt_and_untrusted_payload(self):
        generator = ScriptedGenerator(search("SSH brute force"), FINISH, decision(["R1"]))
        agent(generator).investigate(INCIDENT, POLICY)
        system = generator.calls[-1]["messages"][0]["content"]
        self.assertEqual(system, (ROOT / "rag/vector/prompt.txt").read_bytes().decode("utf-8"))
        payload = json.loads(generator.calls[-1]["messages"][1]["content"])
        self.assertEqual(set(payload), {"untrusted_incident", "fixed_proposal_policy",
                                        "reference_passages", "required_output"})
        self.assertEqual(payload["reference_passages"][0]["reference_id"], "R1")

    def test_budget_forces_finish_without_extra_model_call(self):
        generator = ScriptedGenerator(search("query one"), search("query two"), decision())
        outcome = agent(generator, max_tool_calls=2).investigate(INCIDENT, POLICY)
        self.assertIsNone(outcome.error)
        self.assertEqual(len(generator.calls), 3)
        self.assertEqual(sum(s["component"] == "retrieval" for s in outcome.trace["steps"]), 2)

    def test_repeated_call_is_rejected_but_not_fatal(self):
        generator = ScriptedGenerator(search("same"), search("same"), FINISH, decision(["R1"]))
        retriever = FakeRetriever()
        outcome = agent(generator, retriever).investigate(INCIDENT, POLICY)
        self.assertIsNone(outcome.error)
        self.assertEqual(len(retriever.queries), 1)
        failed = [s for s in outcome.trace["steps"] if s["status"] == "error"]
        self.assertEqual(failed[0]["error"]["code"], "validation_error")
        observations = json.loads(generator.calls[2]["messages"][1]["content"])["observations"]
        self.assertEqual(observations[1]["status"], "error")
        self.assert_trace(outcome, "ok")

    def test_tool_dependency_failure_is_recorded_and_decision_has_no_citations(self):
        generator = ScriptedGenerator(search("brute force"), FINISH, decision())
        outcome = agent(generator, FakeRetriever(error=OSError("down"))).investigate(INCIDENT, POLICY)
        self.assertIsNone(outcome.error)
        self.assertEqual(outcome.result["evidence"], [])
        step = outcome.trace["steps"][1]
        self.assertEqual((step["status"], step["error"]["code"]), ("error", "dependency_unavailable"))
        self.assertNotIn("down", json.dumps(outcome.trace))
        self.assertEqual(generator.calls[-1]["schema"]["properties"]["citation_ids"], {"type": "array", "maxItems": 0})

    def test_empty_retrieval_is_explicit(self):
        generator = ScriptedGenerator(search("nothing"), FINISH, decision())
        outcome = agent(generator, FakeRetriever(results=[])).investigate(INCIDENT, POLICY)
        observations = json.loads(generator.calls[1]["messages"][1]["content"])["observations"]
        self.assertEqual(observations[0]["status"], "empty")
        self.assertEqual(outcome.result["evidence"], [])

    def test_out_of_contract_tool_evidence_is_rejected(self):
        bad = chunk(1)
        bad["source"] = "unknown_source"
        generator = ScriptedGenerator(search("bad"), FINISH, decision())
        outcome = agent(generator, FakeRetriever(results=[bad])).investigate(INCIDENT, POLICY)
        self.assertEqual(outcome.trace["steps"][1]["error"]["code"], "invalid_output")
        self.assertEqual(outcome.result["evidence"], [])

    def test_unlisted_tool_choice_fails_closed(self):
        forged = {"reason": "x", "action": "call_tool", "tool": "shell", "arguments": {"cmd": "id"}}
        outcome = agent(ScriptedGenerator(forged)).investigate(INCIDENT, POLICY)
        self.assertIsNone(outcome.result)
        self.assertEqual((outcome.error["code"], outcome.stage), ("invalid_output", "planner"))
        self.assert_trace(outcome, "error")

    def test_malformed_planner_json_fails_closed(self):
        outcome = agent(ScriptedGenerator("not json")).investigate(INCIDENT, POLICY)
        self.assertEqual(outcome.error["code"], "invalid_output")
        self.assert_trace(outcome, "error")

    def test_inline_citation_marker_is_rejected(self):
        bad = decision(["R1"], summary="Brute force [R1]")
        outcome = agent(ScriptedGenerator(search("brute force"), FINISH, bad)).investigate(INCIDENT, POLICY)
        self.assertEqual((outcome.error["code"], outcome.stage), ("invalid_output", "citations"))

    def test_unpermitted_block_proposal_is_rejected(self):
        action = {"target": "linux-01", "source_ip": "192.0.2.10", "reason": "r", "expected_effect": "e",
                  "risks": "r", "rollback_plan": "p"}
        bad = decision(recommended_actions=[action])
        outcome = agent(ScriptedGenerator(FINISH, bad)).investigate(INCIDENT, POLICY)
        self.assertEqual((outcome.error["code"], outcome.stage), ("invalid_output", "proposal_policy"))
        self.assert_trace(outcome, "error")

    def test_inference_timeout_and_unavailability(self):
        for error, code in ((RunnerTimeout(), "timeout"), (RunnerUnavailable(), "dependency_unavailable")):
            outcome = agent(ScriptedGenerator(error)).investigate(INCIDENT, POLICY)
            self.assertEqual(outcome.error["code"], code)
            self.assertTrue(outcome.error["retryable"])
            self.assert_trace(outcome, "error")

    def test_expired_deadline_makes_no_model_call(self):
        generator = ScriptedGenerator(FINISH)
        outcome = agent(generator).investigate(INCIDENT, POLICY, deadline=time.monotonic() - 1)
        self.assertEqual(outcome.error["code"], "timeout")
        self.assertEqual(generator.calls, [])

    def test_evidence_limit_and_context_budget(self):
        many = [chunk(i, document=f"T{1000 + i}") for i in range(5)]
        generator = ScriptedGenerator(search("brute force"), FINISH, decision())
        outcome = agent(generator, FakeRetriever(results=many), max_evidence=3,
                        max_context_chars=500).investigate(INCIDENT, POLICY)
        passages = json.loads(generator.calls[-1]["messages"][1]["content"])["reference_passages"]
        self.assertLessEqual(len(passages), 3)
        self.assertLessEqual(sum(len(p["text"]) for p in passages), 500)
        self.assertEqual(len(outcome.result["evidence"]), len(passages))

    def test_token_counter_keeps_only_passages_within_limit(self):
        many = [chunk(i, document=f"T{1000 + i}") for i in range(4)]
        # Fake count: 1000 tokens of overhead plus 400 per passage; limit admits two.
        def count(messages, deadline):
            return 1000 + 400 * len(json.loads(messages[1]["content"])["reference_passages"])
        generator = ScriptedGenerator(search("brute force"), FINISH, decision())
        outcome = agent(generator, FakeRetriever(results=many), token_counter=count,
                        decision_input_limit=1900).investigate(INCIDENT, POLICY)
        passages = json.loads(generator.calls[-1]["messages"][1]["content"])["reference_passages"]
        self.assertEqual(len(passages), 2)
        self.assertEqual(len(outcome.result["evidence"]), 2)

    def test_token_counter_failure_is_traced(self):
        def count(messages, deadline):
            raise RunnerUnavailable()
        generator = ScriptedGenerator(search("brute force"), FINISH)
        outcome = agent(generator, token_counter=count, decision_input_limit=1900).investigate(INCIDENT, POLICY)
        self.assertEqual((outcome.error["code"], outcome.stage), ("dependency_unavailable", "context_budget"))
        self.assert_trace(outcome, "error")

    def test_run_configuration_is_closed(self):
        from agents.run import configuration
        config = configuration()
        self.assertEqual((config["workflow"], config["mode"]), ("single_agent", "vector"))
        with self.assertRaises(ValueError):
            agent(ScriptedGenerator(), token_counter=lambda m, d: 1)

    def test_invalid_inputs_are_rejected_before_running(self):
        with self.assertRaises(Exception):
            agent(ScriptedGenerator()).investigate({"incident_id": "x"}, POLICY)
        unsafe = {**POLICY, "execution_enabled": True}
        with self.assertRaises(ValueError):
            agent(ScriptedGenerator()).investigate(INCIDENT, unsafe)
        with self.assertRaises(ValueError):
            agent(ScriptedGenerator(), mode="no_rag")


class ToolRegistryTests(unittest.TestCase):
    def setUp(self):
        self.lookups = []

        def lookup(value, deadline):
            self.lookups.append(value)
            return [{"evidence_id": "ti:1", "source": "threat_intel", "source_record_id": "feed:1",
                     "snapshot_ref": "feed-snapshot", "content": "Listed scanner.", "score": None,
                     "score_kind": "none", "retrieval_method": "ioc"}]
        self.registry = ToolRegistry([ioc_lookup_tool(lookup)])
        self.deadline = time.monotonic() + 60

    def call(self, name, arguments):
        return self.registry.call(name, arguments, INCIDENT, self.deadline)

    def test_unknown_tool_and_invalid_arguments(self):
        with self.assertRaises(ToolError) as caught:
            self.call("shell", {})
        self.assertEqual(caught.exception.code, "permission_denied")
        with self.assertRaises(ToolError) as caught:
            self.call("ioc_lookup", {"value": "192.0.2.10", "extra": 1})
        self.assertEqual(caught.exception.code, "validation_error")

    def test_arguments_must_be_observed_incident_entities(self):
        with self.assertRaises(ToolError) as caught:
            self.call("ioc_lookup", {"value": "198.51.100.7"})
        self.assertEqual(caught.exception.code, "permission_denied")
        self.assertEqual(self.lookups, [])
        self.assertEqual(len(self.call("ioc_lookup", {"value": "192.0.2.10"})), 1)
        self.assertEqual(self.lookups, ["192.0.2.10"])

    def test_registry_rejects_open_or_duplicate_tools(self):
        open_args = Tool("open_tool", "d", {"type": "object"}, "rag", lambda *a: [])
        with self.assertRaises(ValueError):
            ToolRegistry([open_args])
        tool = ioc_lookup_tool(lambda v, d: [])
        with self.assertRaises(ValueError):
            ToolRegistry([tool, tool])

    def test_planner_schema_only_offers_registered_tools(self):
        schema = planner_schema(self.registry)
        tools = {o["properties"].get("tool", {}).get("const") for o in schema["anyOf"]}
        self.assertEqual(tools, {None, "ioc_lookup"})


if __name__ == "__main__":
    unittest.main()
