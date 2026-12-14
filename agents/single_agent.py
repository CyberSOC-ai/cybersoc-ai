"""Single orchestrated LangGraph investigation agent: the #101 agent baseline.

plan --call_tool--> act --> plan ... --finish/budget--> decide --> END

The planner is the shared SLM constrained to a JSON choice of one allowlisted
tool or `finish`. Tools only read evidence. The decision step reuses the Vector
RAG decision prompt and the shared decision/result contracts, so a comparison
with the fixed pipelines isolates the workflow. Response actions stay proposals.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import time
from typing import TypedDict
from uuid import uuid4

from jsonschema import Draft202012Validator, ValidationError
from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph

from ai.runtime.contracts import (InvalidOutput, RunnerTimeout, RunnerUnavailable,
                                  contract_validators, decision_schema, strict_json)
from ai.runtime.policy import ProposalPolicy

from .tools import ROOT, ToolError, ToolRegistry
from .trajectory import Trajectory

PLANNER_PROMPT = Path(__file__).with_name("planner.txt")
# Same decision prompt as Vector RAG: mode comparisons then isolate the agent loop.
DECISION_PROMPT = ROOT / "rag/vector/prompt.txt"
WORKFLOW = "single_agent"
AGENT = "investigation"
MODES = ("vector", "graph", "hybrid")
REASON = {"type": "string", "minLength": 1, "maxLength": 600}
EXCERPT_CHARS = 300


class AgentState(TypedDict):
    plan_turns: int
    tool_calls: int
    observations: list
    evidence: list
    choice: dict | None
    result: dict | None


@dataclass
class AgentOutcome:
    """Always returned, also on failure, so failed runs keep complete trajectories."""

    result: dict | None
    trace: dict
    records: dict
    error: dict | None = None
    stage: str | None = None
    measurements: list = field(default_factory=list)


@dataclass
class _Run:
    incident: dict
    policy: dict
    deadline: float
    investigation_id: str
    trajectory: Trajectory
    measurements: list


class _Failure(Exception):
    def __init__(self, error, stage):
        super().__init__(error["message"])
        self.error, self.stage = error, stage


def _error(exc):
    if isinstance(exc, RunnerTimeout):
        return {"code": "timeout", "message": "Investigation deadline exceeded.", "retryable": True}
    if isinstance(exc, RunnerUnavailable):
        return {"code": "dependency_unavailable", "message": "Inference dependency is unavailable.",
                "retryable": True}
    return {"code": "invalid_output", "message": "Agent output failed validation.", "retryable": False}


def planner_schema(registry):
    """Constrained choice: finish, or exactly one allowlisted tool with its argument schema."""
    options = [{"type": "object", "properties": {"reason": REASON, "action": {"const": "finish"}},
                "required": ["reason", "action"], "additionalProperties": False}]
    for tool in registry:
        options.append({"type": "object", "properties": {
            "reason": REASON, "action": {"const": "call_tool"}, "tool": {"const": tool.name},
            "arguments": tool.arguments},
            "required": ["reason", "action", "tool", "arguments"], "additionalProperties": False})
    return {"anyOf": options}


def output_schema(aliases):
    schema = decision_schema()
    schema["properties"]["citation_ids"] = (
        {"type": "array", "items": {"enum": aliases}, "uniqueItems": True, "maxItems": len(aliases)}
        if aliases else {"type": "array", "maxItems": 0})
    schema["required"].append("citation_ids")
    return schema


def _call_key(tool, arguments):
    return tool, json.dumps(arguments, sort_keys=True, ensure_ascii=False)


class SingleAgent(ProposalPolicy):
    """`generator.generate(messages, schema, deadline) -> (text, measurement)`, e.g. LlamaServer.

    Optional `token_counter(messages, deadline) -> int` lets the decision step keep
    only the passages that fit `decision_input_limit` tokens, as Vector RAG does.
    """

    def __init__(self, generator, registry: ToolRegistry, versions, *, mode="vector",
                 max_plan_turns=4, max_tool_calls=3, max_evidence=8, max_context_chars=6000,
                 timeout_seconds=600, token_counter=None, decision_input_limit=None, root=ROOT):
        if (mode not in MODES or not 1 <= max_tool_calls <= max_plan_turns <= 10
                or not 1 <= max_evidence <= 50 or not 500 <= max_context_chars <= 64000
                or not 0 < timeout_seconds <= 3600
                or (token_counter is None) != (decision_input_limit is None)
                or (decision_input_limit is not None and not 256 <= decision_input_limit <= 131072)):
            raise ValueError("Invalid agent configuration")
        self.token_counter, self.decision_input_limit = token_counter, decision_input_limit
        if set(versions) != {"model", "prompt", "dataset", "configuration", "commit"}:
            raise ValueError("Five trace version keys are required")
        self.generator, self.registry, self.versions, self.mode = generator, registry, deepcopy(versions), mode
        self.max_plan_turns, self.max_tool_calls = max_plan_turns, max_tool_calls
        self.max_evidence, self.max_context_chars = max_evidence, max_context_chars
        self.timeout_seconds, self.root = timeout_seconds, root
        self.checks = contract_validators(root)
        self.planner_prompt = PLANNER_PROMPT.read_bytes().decode("utf-8")
        self.decision_prompt = DECISION_PROMPT.read_bytes().decode("utf-8")
        self.planner_schema = planner_schema(registry)
        Draft202012Validator.check_schema(self.planner_schema)
        graph = StateGraph(AgentState)
        graph.add_node("plan", self._plan)
        graph.add_node("act", self._act)
        graph.add_node("decide", self._decide)
        graph.add_edge(START, "plan")
        graph.add_conditional_edges("plan", self._route, {"act": "act", "decide": "decide"})
        graph.add_edge("act", "plan")
        graph.add_edge("decide", END)
        self.graph = graph.compile()
        # plan+act per tool call, one budget-forced plan, decide, plus margin.
        self.recursion_limit = 2 * max_plan_turns + 4

    # ---- public interface -------------------------------------------------

    def investigate(self, incident, policy, *, investigation_id=None, trace_id=None, deadline=None):
        started = time.monotonic()
        limit = started + self.timeout_seconds
        deadline = min(deadline, limit) if deadline is not None else limit
        self.checks["incident"].validate(incident)
        policy = deepcopy(policy)
        self._check_policy(policy)
        trajectory = Trajectory(incident_id=incident["incident_id"],
                                trace_id=trace_id or "TRC-" + uuid4().hex, workflow=WORKFLOW,
                                mode=self.mode, versions=self.versions, root=self.root)
        run = _Run(deepcopy(incident), policy, deadline, investigation_id or "INV-" + uuid4().hex,
                   trajectory, [])
        initial = {"plan_turns": 0, "tool_calls": 0, "observations": [], "evidence": [],
                   "choice": None, "result": None}
        error, stage, result = None, None, None
        try:
            state = self.graph.invoke(initial, config={"configurable": {"run": run},
                                                       "recursion_limit": self.recursion_limit})
            result = state["result"]
        except _Failure as failure:
            error, stage = failure.error, failure.stage
        except GraphRecursionError:
            error, stage = ({"code": "invalid_output", "message": "Agent step budget exceeded.",
                             "retryable": False}, "graph")
        return AgentOutcome(result, trajectory.finish(error), trajectory.records, error, stage,
                            run.measurements)

    # ---- graph nodes --------------------------------------------------------

    @staticmethod
    def _route(state):
        return "act" if state["choice"]["action"] == "call_tool" else "decide"

    def _plan(self, state: AgentState, config: RunnableConfig):
        run = config["configurable"]["run"]
        if state["plan_turns"] >= self.max_plan_turns or state["tool_calls"] >= self.max_tool_calls:
            # Trusted code ends the loop; no model call and no trajectory step.
            return {"choice": {"action": "finish", "reason": "Tool or planning budget exhausted."}}
        messages = self.planner_messages(run.incident, state)
        choice = self._generate(run, messages, self.planner_schema, "planner", lambda c: c)
        return {"plan_turns": state["plan_turns"] + 1, "choice": choice}

    def _act(self, state: AgentState, config: RunnableConfig):
        run = config["configurable"]["run"]
        choice, started = state["choice"], time.monotonic()
        call = {"tool": choice["tool"], "arguments": choice["arguments"]}
        calls = state["tool_calls"] + 1
        observation = {"call": calls, **deepcopy(call)}
        try:
            previous = {_call_key(o["tool"], o["arguments"]) for o in state["observations"]}
            if _call_key(call["tool"], call["arguments"]) in previous:
                raise ToolError("validation_error", "Repeated tool call with identical arguments.")
            evidence = self.registry.call(call["tool"], call["arguments"], run.incident, run.deadline)
        except ToolError as exc:
            run.trajectory.record(component="retrieval", tool=call["tool"], started=started,
                                  payload=call, error=exc.as_error())
            if exc.code == "timeout":
                raise _Failure(exc.as_error(), "tool") from exc
            # Other tool failures are explicit observations; the planner may try another path.
            observation.update(status="error", error=exc.message)
            return {"tool_calls": calls, "observations": [*state["observations"], observation]}
        known = {e["evidence_id"] for e in state["evidence"]}
        fresh = [e for e in evidence if e["evidence_id"] not in known]
        kept = fresh[:max(0, self.max_evidence - len(state["evidence"]))]
        run.trajectory.record(component="retrieval", tool=call["tool"], started=started, payload=call,
                              output={"evidence": evidence,
                                      "kept_evidence_ids": [e["evidence_id"] for e in kept]})
        observation.update(status="ok" if evidence else "empty", results=[
            {"evidence_id": e["evidence_id"], "source": e["source"],
             "source_record_id": e["source_record_id"], "excerpt": e["content"][:EXCERPT_CHARS],
             "kept": e in kept} for e in evidence])
        return {"tool_calls": calls, "observations": [*state["observations"], observation],
                "evidence": [*state["evidence"], *kept]}

    def _decide(self, state: AgentState, config: RunnableConfig):
        run = config["configurable"]["run"]
        selected, used = [], 0
        try:
            for item in state["evidence"]:
                if used + len(item["content"]) > self.max_context_chars:
                    continue
                if self.token_counter is not None:
                    trial, _ = self.decision_messages(run.incident, run.policy, [*selected, item])
                    if self.token_counter(trial, run.deadline) > self.decision_input_limit:
                        continue
                selected.append(item)
                used += len(item["content"])
        except (RunnerTimeout, RunnerUnavailable, InvalidOutput, ValueError, KeyError, TypeError) as exc:
            raise _Failure(_error(exc), "context_budget") from exc
        messages, schema = self.decision_messages(run.incident, run.policy, selected)
        aliases = {"R" + str(i + 1): e for i, e in enumerate(selected)}
        result = self._generate(run, messages, schema, "decision", lambda c: self._result(c, aliases, run))
        return {"result": result}

    # ---- prompts ---------------------------------------------------------------

    def planner_messages(self, incident, state):
        payload = {"untrusted_incident": incident, "tool_catalog": self.registry.catalog(),
                   "observations": state["observations"],
                   "remaining_budget": {"tool_calls": self.max_tool_calls - state["tool_calls"],
                                        "planning_turns": self.max_plan_turns - state["plan_turns"]},
                   "required_output": self.planner_schema}
        return [{"role": "system", "content": self.planner_prompt},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]

    def decision_messages(self, incident, policy, evidence):
        """Vector RAG decision payload shape; passages are aliased R1..Rn."""
        aliases = ["R" + str(i + 1) for i in range(len(evidence))]
        schema = output_schema(aliases)
        payload = {"untrusted_incident": incident, "fixed_proposal_policy": policy,
                   "reference_passages": [{"reference_id": a, "source": e["source"],
                                           "source_record_id": e["source_record_id"],
                                           "text": e["content"]} for a, e in zip(aliases, evidence)],
                   "required_output": schema}
        return [{"role": "system", "content": self.decision_prompt},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}], schema

    # ---- helpers -------------------------------------------------------------

    def _generate(self, run, messages, schema, stage, convert):
        """One bounded model call, recorded as an `investigation` agent step."""
        started = time.monotonic()
        payload = {"stage": stage, "messages": messages}
        raw = measurement = None
        try:
            if started >= run.deadline:
                raise RunnerTimeout("Investigation deadline exceeded")
            raw, measurement = self.generator.generate(messages, schema, run.deadline)
            run.measurements.append({"stage": stage, **(measurement or {})})
            if time.monotonic() >= run.deadline:
                raise RunnerTimeout("Investigation deadline exceeded")
            if not isinstance(raw, str) or len(raw.encode("utf-8")) > 131072:
                raise InvalidOutput("Output size", stage=stage)
            candidate = strict_json(raw)
            Draft202012Validator(schema).validate(candidate)
            output = convert(candidate)
        except (RunnerTimeout, RunnerUnavailable, InvalidOutput, ValidationError, ValueError) as exc:
            error = _error(exc)
            failed_stage = getattr(exc, "stage", stage)
            run.trajectory.record(component="agent", agent=AGENT, started=started,
                                  payload={**payload, "raw_output": raw, "failed_stage": failed_stage},
                                  error=error)
            raise _Failure(error, failed_stage) from exc
        run.trajectory.record(component="agent", agent=AGENT, started=started, payload=payload,
                              output={"raw_output": raw, "parsed": candidate, "measurement": measurement})
        return output

    def _result(self, candidate, aliases, run):
        if re.search(r"\[R\d+\]", candidate["summary"]):
            raise InvalidOutput("Use citation_ids as the single citation representation", stage="citations")
        if not set(candidate["citation_ids"]) <= set(aliases):
            raise InvalidOutput("Unknown reference identity", stage="citations")
        try:
            self._check_source_roles(candidate["recommended_actions"], run.incident, run.policy)
            actions = [self._action(a, run.incident, run.policy) for a in candidate["recommended_actions"]]
        except ValueError as exc:
            raise InvalidOutput("Proposal violates policy", stage="proposal_policy") from exc
        if len({(a["target"], a["arguments"]["source_ip"]) for a in actions}) != len(actions):
            raise InvalidOutput("Duplicate response proposal", stage="proposal_policy")
        summary = candidate["summary"]
        if candidate["citation_ids"]:
            # Deterministic identity rendering, not semantic repair of model output.
            summary += " " + " ".join("[" + aliases[a]["evidence_id"] + "]" for a in candidate["citation_ids"])
        result = {"schema_version": "1.0.0", "incident_id": run.incident["incident_id"],
                  "investigation_id": run.investigation_id, "trace_id": run.trajectory.trace["trace_id"],
                  "mode": self.mode, "status": "ok", "summary": summary,
                  **{k: candidate[k] for k in ("triage_verdict", "risk_level", "mitre_techniques")},
                  "evidence": list(aliases.values()), "recommended_actions": actions}
        try:
            self.checks["investigation-result"].validate(result)
        except ValidationError as exc:
            raise InvalidOutput("Result contract mismatch", stage="result_contract") from exc
        return result
