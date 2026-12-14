"""Versioned agent trajectories in the shared v1 trace contract (CDC §6.5)."""

from copy import deepcopy
import time

from ai.runtime.contracts import contract_validators
from ai.runtime.provenance import utc

from .tools import ROOT

AGENTS = ("triage", "investigation", "rag", "knowledge_graph", "threat_intelligence", "response")
COMPONENTS = ("agent", "retrieval")


class Trajectory:
    """Records every agent and tool step; payloads stay in `records`, refs go in the trace."""

    def __init__(self, *, incident_id, trace_id, workflow, mode, versions, root=ROOT):
        self.check = contract_validators(root)["trace"]
        self.trace = {"schema_version": "1.0.0", "trace_id": trace_id, "incident_id": incident_id,
                      "workflow": workflow, "mode": mode, "versions": deepcopy(versions),
                      "started_at": utc(), "steps": []}
        self.records = {}

    def record(self, *, component, started, payload, output=None, error=None, agent=None, tool=None):
        if component not in COMPONENTS or (component == "agent") != (agent in AGENTS):
            raise ValueError("Invalid trajectory step")
        number = len(self.trace["steps"]) + 1
        step = {"step": number, "component": component, "input_ref": f"steps/{number}/input",
                "status": "error" if error else "ok",
                "latency_ms": max(0.0, (time.monotonic() - started) * 1000)}
        if agent:
            step["agent"] = agent
        if tool:
            step["tool"] = tool
        self.records[step["input_ref"]] = deepcopy(payload)
        if error:
            step["error"] = deepcopy(error)
        else:
            step["output_ref"] = f"steps/{number}/output"
            self.records[step["output_ref"]] = deepcopy(output)
        self.trace["steps"].append(step)
        return step

    def finish(self, error=None):
        trace = {**deepcopy(self.trace), "finished_at": utc(), "status": "error" if error else "ok"}
        if error:
            trace["error"] = deepcopy(error)
        self.check.validate(trace)
        return trace
