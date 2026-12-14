# Agents — single-agent baseline (#101)

Issue: [#101](https://github.com/CyberSOC-ai/cybersoc-ai/issues/101). Decision record: [ADR-004](../docs/adr/ADR-004.md).

This package holds the LangGraph investigation agents. The **single orchestrated
agent** is the agent baseline. The six-role multi-agent workflow will reuse its
tools, contracts, controls and trajectories, and both are compared later.

## Workflow

```mermaid
flowchart LR
    S((start)) --> P[plan: SLM picks one tool or finish]
    P -- call_tool --> A[act: allowlisted tool]
    A --> P
    P -- finish / budget --> D[decide: SLM decision + citations]
    D --> E((end))
```

| Node | What it does |
|---|---|
| `plan` | One bounded model call constrained by a JSON schema: `finish`, or one registered tool with that tool's argument schema. Trusted code forces `finish` when the tool or planning budget is spent. |
| `act` | Runs the chosen tool through `ToolRegistry`: allowlist, argument schema, deadline, evidence contract, sanitized errors. Repeated identical calls are refused. Tool failures become observations the planner can react to; a deadline failure ends the run. |
| `decide` | One model call with the **Vector RAG decision prompt** (`rag/vector/prompt.txt`) and the same payload shape, so comparisons with the fixed pipelines isolate the agent loop. Output must pass `decision_schema()`, citation, proposal-policy and `investigation-result` checks. |

## Files

| File | Purpose |
|---|---|
| [`single_agent.py`](single_agent.py) | `SingleAgent` graph, budgets, decision validation, `AgentOutcome` |
| [`tools.py`](tools.py) | `ToolRegistry`, `ToolError`, `vector_search_tool` (B0 retriever), interface adapters `graph_neighbors_tool` (#97) and `ioc_lookup_tool` (#96) |
| [`trajectory.py`](trajectory.py) | Step recorder producing a v1 `trace` (`workflow: single_agent`) plus per-step input/output records |
| [`planner.txt`](planner.txt) | Planner system prompt |

## Usage

```python
from agents.single_agent import SingleAgent
from agents.tools import ToolRegistry, vector_search_tool

registry = ToolRegistry([vector_search_tool(retriever, "shared-dev-v1")])  # rag.vector.retrieval.Retriever
agent = SingleAgent(llama_server, registry, versions)                      # ai.runtime.llama_server.LlamaServer
outcome = agent.investigate(incident, policy)                              # policy from ai.runtime.policy.incident_policy
outcome.result   # investigation-result, or None on failure
outcome.trace    # schema-valid trace, also on failure
outcome.records  # payload for every step's input_ref/output_ref
outcome.error, outcome.stage
```

`versions` needs `model`, `prompt`, `dataset`, `configuration` and a 40-character `commit`.

Defaults: 3 tool calls, 4 planning turns, 8 evidence items, 6,000 characters of
passage text in the decision prompt, 600-second deadline. `mode` is the result's
retrieval mode (`vector` while only Vector RAG is real; `graph` or `hybrid` later).

## Controls

- Agents only **propose**. There is no approval or execution path; `block_ip`
  proposals pass the shared `ProposalPolicy` and stay `proposed`.
- The model can only reach tools in the registry. The planner grammar offers only
  registered tools, and the registry re-checks name and arguments server side.
- Graph and IOC tools accept only entities observed in the incident.
- Incident text, tool observations and passages are labelled untrusted data.
- Every model call and tool call is a trace step; failures carry sanitized
  `common.schema.json` errors and never echo tool or model content.
- LangSmith tracing is not configured. Do not set `LANGSMITH_TRACING`; traces
  stay in the repository's own trace records.

## Tests

```bash
docker compose run --rm -T dev python -B -m unittest discover -s tests/agents -v
```

The tests use a scripted generator and fake tools. They prove control flow,
validation and tracing, not investigation quality.

## Real-model run

`agents/run.py` runs the agent over the `shared-dev-v1` incidents with the pinned
Qwen runtime and a published Vector RAG index. It runs in its own image
(`agents/Dockerfile`: the Vector RAG embedding stack plus LangGraph), because the
agent embeds queries while it runs. The container joins the Qdrant store's
network namespace, which has no external network, so Qdrant and llama.cpp are
loopback only. Nothing is downloaded during a run.

Prerequisites, as in the [runtime](../ai/runtime/README.md),
[data](../datasets/SHARED_DEV_V1.md) and [Vector RAG](../rag/vector/README.md) guides:
the verified release under `datasets/releases/shared-dev-v1`, the Qwen GGUF and
Linux llama.cpp b11827 under `artifacts/local-inference/`, and the BGE model
under `artifacts/retained-models/legacy-bge/trial`.

```sh
docker build -f agents/Dockerfile -t cybersoc-agent:baseline-v1 .
export AGENT_IMAGE="$(docker image inspect --format '{{.Id}}' cybersoc-agent:baseline-v1)"
export VECTOR_EMBED_IMAGE="$AGENT_IMAGE"    # the agent image also contains the embedding stack
bash infrastructure/run-vector.sh start
bash infrastructure/run-vector.sh build --output /artifacts/agent-build-v1
bash infrastructure/run-vector.sh publish --build /artifacts/agent-build-v1 --output /artifacts/agent-receipt-v1.json
bash infrastructure/run-agent.sh preflight --build /artifacts/agent-build-v1 --receipt /artifacts/agent-receipt-v1.json --output /runs/my-preflight
bash infrastructure/run-agent.sh investigate --build /artifacts/agent-build-v1 --receipt /artifacts/agent-receipt-v1.json --output /runs/my-run
bash infrastructure/run-vector.sh stop
```

Add `--case CASE_ID` to run one incident. In the launcher, `/artifacts` is
`artifacts/local-inference/vector-v1` (read-only) and `/runs` is
`artifacts/local-inference/agent-v1`. On Windows Git Bash, set
`MSYS_NO_PATHCONV=1` first so container paths are not rewritten.

`preflight` starts the model server and checks that each first planner prompt
fits the input budget, without generating. Each run directory holds
`freeze.json` (source snapshot hashes, configurations, image, commit), and per
incident `input.json`, `policy.json`, `trace.json`, `trajectory.json`,
`measurements.json` and `result.json` or `failure.json`, plus a sealed
`report.json` and `artifact-manifest.json`. The decision step fits passages to
the token limit with the model's own tokenizer, as Vector RAG does.

Settings live in [`config.json`](config.json): 3 tool calls, 4 planning turns,
8 evidence items, 6,000 passage characters and a 900-second deadline per incident.

## First development run (2026-12-10)

Local Windows PC with Docker Desktop, CPU only, uncommitted working tree
(`freeze.json` records `dirty: true`). Qwen2.5-1.5B Q4_K_M, the `shared-dev-v1`
release (7 synthetic incidents), and a fresh index of 718 passages from 21
documents. The retrieval check found a known reference for 18 of 18 answerable
questions. Preflight: first planner prompts were 884–1,004 tokens.

| Measure | Value |
|---|---|
| Contract-valid results | 6 of 7 |
| Failures | 1: `B0-WIN-GROUP-001` proposed `block_ip` with `source_ip: "unknown"`; `ProposalPolicy` rejected it (fail closed, as intended) |
| Model calls / tool calls | 26 / 15 |
| Time per incident | 36–107 s |
| Verdicts | 5 `undetermined`, 1 `false_positive`; every risk `medium`; no ATT&CK mapping |

What the trajectories show (development observations, not scored quality):

- The model repeated an identical tool call in 6 of 7 incidents. The repeat
  guard refused each one, but they used up tool budget.
- Some queries copied raw identifiers (`report-reader`, `C:\AppLogs`) despite
  the planner prompt.
- No result included an ATT&CK technique, even with brute-force passages cited.

These are the first inputs for tuning the planner (for example, showing
already-used queries or ending the loop after a refused repeat) before the
single vs multi-agent comparison.

## Status and limitations

- Implemented: graph, tool registry, Vector RAG adapter, trajectories, offline
  tests, and the real-model run command with preflight.
- Not yet: backend API exposure (#98), real Graph (#97) and IOC (#96) tools,
  scored single-agent metrics, the six-agent workflow and the single vs
  multi-agent comparison.
- Contract-valid results show that the workflow executes correctly, not that
  verdicts or mappings are right. Quality needs the reviewed evaluation (#99).
