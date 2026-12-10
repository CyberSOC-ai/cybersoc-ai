"""Real-model single-agent runs over the shared release, restored index and Qwen runtime.

Runs inside the agent image (infrastructure/run-agent.sh): Qdrant and the local
llama.cpp server share one network namespace with no external network. Nothing
is downloaded. Every incident gets input, policy, trace, trajectory records and
either a result or a sanitized failure; the run directory is sealed.
"""

import argparse
import os
from pathlib import Path
import time
from uuid import uuid4

from ai.runtime import provenance as shared
from ai.runtime.configuration import configuration as runtime_configuration
from ai.runtime.contracts import InvalidOutput
from ai.runtime.lifecycle import LocalRuntime
from ai.runtime.llama_server import LlamaServer
from ai.runtime.policy import ProposalPolicy, incident_policy

from .single_agent import DECISION_PROMPT, PLANNER_PROMPT, SingleAgent
from .tools import ROOT, ToolRegistry, vector_search_tool

CONFIG = Path(__file__).with_name("config.json")
IMPLEMENTATION_ID = "single-agent-baseline-v1"


def configuration(path=CONFIG):
    from rag.vector.data import load
    config = load(path)
    expected = {"configuration_id", "workflow", "mode", "vector_configuration_path", "vector_sources",
                "max_plan_turns", "max_tool_calls", "max_evidence", "max_context_chars", "timeout_seconds"}
    if set(config) != expected or config["workflow"] != "single_agent" or config["mode"] != "vector":
        raise ValueError("Invalid agent configuration")
    return config


def token_counter(client):
    """Count tokens exactly as LlamaServer.generate will (chat template + tokenizer)."""
    def count(messages, deadline):
        formatted = next(client._request("/apply-template", {"messages": messages}, deadline))
        tokens = next(client._request("/tokenize", {"content": formatted["prompt"], "add_special": True},
                                      deadline))["tokens"]
        if not isinstance(tokens, list):
            raise InvalidOutput("Invalid tokenization response", stage="context_budget")
        return len(tokens)
    return count


def sources(output):
    """Snapshot every execution source into the run directory and hash it."""
    from rag.vector.data import digest
    paths = [*Path(__file__).parent.glob("*.py"), PLANNER_PROMPT, CONFIG,
             Path(__file__).with_name("Dockerfile"), Path(__file__).with_name("requirements.txt"),
             ROOT / "infrastructure/run-agent.sh", DECISION_PROMPT, ROOT / "rag/vector/config.json",
             ROOT / "rag/vector/requirements.txt", ROOT / "rag/__init__.py", ROOT / "ai/runtime/__init__.py",
             *(ROOT / "rag/vector").glob("*.py"), *(ROOT / "backend/contracts/v1").glob("*.schema.json"),
             *(ROOT / p for p in shared.SOURCES)]
    hashes = {}
    for path in sorted(set(paths)):
        if path.is_symlink():
            raise ValueError("Symlinked execution source")
        rel = path.relative_to(ROOT)
        target = output / "source" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
        hashes[str(rel)] = digest(path)
    return hashes


def run(release, build, receipt, output, *, config_path=CONFIG, case=None, preflight=False):
    from rag.vector.data import configuration as vector_configuration
    from rag.vector.data import digest, identity, incidents, load, save, seal
    from rag.vector.retrieval import Retriever

    config = configuration(config_path)
    vconfig = vector_configuration(ROOT / config["vector_configuration_path"])
    inputs, release_manifest = incidents(release, vconfig)
    if case:
        inputs = [i for i in inputs if i["incident_id"] == case]
        if not inputs:
            raise ValueError("Unknown selected incident")
    policy_path, llm_path = ROOT / vconfig["proposal_policy_path"], ROOT / vconfig["llm_configuration_path"]
    if (digest(policy_path) != vconfig["proposal_policy_sha256"]
            or digest(llm_path) != vconfig["llm_configuration_sha256"]):
        raise ValueError("Trusted policy/runtime configuration changed")
    base_policy = load(policy_path)
    ProposalPolicy._check_policy(base_policy)
    runtime = runtime_configuration(llm_path)
    output = Path(output)
    if output.resolve().is_relative_to(Path(release).resolve()):
        raise ValueError("Output cannot modify source release")
    retriever = Retriever(build, receipt, vconfig)
    client = LlamaServer(port=runtime["port"], max_input_tokens=runtime["max_input_tokens"],
                         max_output_tokens=runtime["max_output_tokens"], seed=runtime["seed"],
                         context_tokens=runtime["context_tokens"])
    output.mkdir(parents=True, exist_ok=False)
    freeze = {"source_sha256": sources(output), "agent_configuration": config,
              "vector_configuration": vconfig, "vector_configuration_sha256": identity(vconfig),
              "build_sha256": retriever.build_sha, "receipt": load(receipt), "runtime": runtime,
              "release_manifest_sha256": vconfig["release_manifest_sha256"],
              "execution_image": os.environ.get("AGENT_EXECUTION_IMAGE", "not_recorded"),
              "implementation_id": IMPLEMENTATION_ID, "frozen_at_utc": shared.utc(),
              "commit": shared.git_state(), "preflight": preflight}
    save(output / "freeze.json", freeze)
    versions = {"model": runtime["model_sha256"],
                "prompt": identity({"planner": digest(PLANNER_PROMPT), "decision": digest(DECISION_PROMPT)}),
                "dataset": vconfig["release_manifest_sha256"], "configuration": identity(freeze),
                "commit": freeze["commit"][0]}
    registry = ToolRegistry([vector_search_tool(retriever, vconfig["release_id"],
                                                sources=tuple(config["vector_sources"]))],
                            max_results=vconfig["top_k"])
    agent = SingleAgent(client, registry, versions, mode=config["mode"],
                        max_plan_turns=config["max_plan_turns"], max_tool_calls=config["max_tool_calls"],
                        max_evidence=config["max_evidence"], max_context_chars=config["max_context_chars"],
                        timeout_seconds=config["timeout_seconds"], token_counter=token_counter(client),
                        decision_input_limit=min(vconfig["generation_input_limit"], runtime["max_input_tokens"]))
    report = {"run_id": "RUN-" + uuid4().hex, "workflow": "single_agent",
              "mode": config["mode"], "started_at": shared.utc(), "status": "running",
              "counts": {"intended": len(inputs), "attempted": 0, "valid": 0, "failed": 0},
              "model_calls": 0, "tool_calls": 0, "evaluator_loaded": False, "external_network": False,
              "execution_enabled": False,
              "quality": "Unscored; contract-valid results and citations do not prove reasoning correctness."}
    try:
        with LocalRuntime(runtime, output / "runtime.log"):
            for incident in inputs:
                iid = incident["incident_id"]
                folder = output / iid
                folder.mkdir()
                policy = incident_policy(base_policy, incident, release_manifest)
                save(folder / "input.json", incident)
                save(folder / "policy.json", policy)
                report["counts"]["attempted"] += 1
                if preflight:
                    # Budget check only: the first planner prompt must fit; no generation.
                    initial = {"observations": [], "tool_calls": 0, "plan_turns": 0}
                    count = token_counter(client)(agent.planner_messages(incident, initial),
                                                  time.monotonic() + runtime["timeout_seconds"])
                    fits = count <= runtime["max_input_tokens"]
                    save(folder / "preflight.json", {"planner_input_tokens": count, "fits": fits})
                    report["counts"]["valid" if fits else "failed"] += 1
                    print(iid + ": preflight " + ("passed" if fits else "failed"), flush=True)
                    continue
                outcome = agent.investigate(incident, policy)
                save(folder / "trace.json", outcome.trace)
                save(folder / "trajectory.json", outcome.records)
                save(folder / "measurements.json", outcome.measurements)
                report["model_calls"] += len(outcome.measurements)
                report["tool_calls"] += sum(s["component"] == "retrieval" for s in outcome.trace["steps"])
                if outcome.error:
                    save(folder / "failure.json", {**outcome.error, "stage": outcome.stage})
                    report["counts"]["failed"] += 1
                else:
                    save(folder / "result.json", outcome.result)
                    report["counts"]["valid"] += 1
                print(iid + ": " + ("failed at " + str(outcome.stage) if outcome.error else "contract-valid"),
                      flush=True)
    except BaseException as exc:
        report["status"] = "failed"
        report["failure_type"] = type(exc).__name__
        raise
    finally:
        if report["status"] != "failed":
            report["status"] = "completed_with_failures" if report["counts"]["failed"] else "completed"
        report["finished_at"] = shared.utc()
        report["counts"]["not_attempted"] = len(inputs) - report["counts"]["attempted"]
        for rel, expected in freeze["source_sha256"].items():
            if digest(ROOT / rel) != expected:
                report["status"] = "source_changed"
        save(output / "report.json", report)
        seal(output, {"format_version": "1.0.0", "run_id": report["run_id"],
                      "report_sha256": digest(output / "report.json")})
        save(output / "artifact-manifest.json", {str(p.relative_to(output)): digest(p)
             for p in sorted(output.rglob("*")) if p.is_file()})
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["preflight", "investigate"])
    parser.add_argument("--release", type=Path, default=ROOT / "datasets/releases/shared-dev-v1")
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--case")
    args = parser.parse_args(argv)
    report = run(args.release, args.build, args.receipt, args.output, config_path=args.config,
                 case=args.case, preflight=args.command == "preflight")
    print({k: report[k] for k in ("run_id", "status", "counts", "model_calls", "tool_calls")})
    return 0 if report["status"] == "completed" else 1


if __name__ == "__main__":
    try:
        status = main()
    except Exception as exc:
        print("Agent command failed: " + type(exc).__name__ + ". Inspect configuration and recorded artifacts.")
        status = 2
    raise SystemExit(status)
