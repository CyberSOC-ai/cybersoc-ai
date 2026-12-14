#!/usr/bin/env bash
# Single-agent baseline (#101) over local artifacts only. No image pulls, builds,
# external network or published ports. Joins the Vector RAG store's network
# namespace (itself --network none), so Qdrant and llama.cpp are loopback-only.
set -euo pipefail
repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"
store_name="cybersoc-vector-v1"
agent_image="${AGENT_IMAGE:?Set AGENT_IMAGE to the full sha256 identity of the agent image}"
[[ "$agent_image" =~ ^sha256:[a-f0-9]{64}$ ]] || { echo "Use a verified content-addressed image" >&2; exit 2; }
command="${1:?Choose preflight or investigate}"
shift
[[ "$command" == preflight || "$command" == investigate ]] || { echo "Choose preflight or investigate" >&2; exit 2; }
[[ "$(docker inspect -f '{{index .Config.Labels "cybersoc.component"}}' "$store_name")" == vector-v1 ]]
[[ "$(docker inspect -f '{{.State.Running}}' "$store_name")" == true ]] || {
  echo "Start the vector store first: bash infrastructure/run-vector.sh start" >&2; exit 2; }
mkdir -p "$repo_root/artifacts/local-inference/agent-v1"
run_commit="$(git rev-parse HEAD)"
run_dirty=false
if [[ -n "$(git status --porcelain)" ]]; then run_dirty=true; fi
docker run --rm --pull=never --network "container:$store_name" --read-only \
  --memory 4g --memory-swap 4g --cpus 4 --user "$(id -u):$(id -g)" \
  --cap-drop ALL --security-opt no-new-privileges \
  -e "AGENT_EXECUTION_IMAGE=$agent_image" -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 \
  -e TOKENIZERS_PARALLELISM=false -e LANGSMITH_TRACING=false \
  -e "CYBERSOC_RUN_COMMIT=$run_commit" -e "CYBERSOC_RUN_DIRTY=$run_dirty" \
  --tmpfs /tmp:rw,nosuid,nodev,size=128m \
  -v "$repo_root:/workspace:ro" \
  -v "$repo_root/artifacts/local-inference/vector-v1:/artifacts:ro" \
  -v "$repo_root/artifacts/local-inference/agent-v1:/runs:rw" \
  -w /workspace --entrypoint python "$agent_image" -B -m agents.run "$command" "$@"
