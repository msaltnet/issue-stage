#!/usr/bin/env bash
set -euo pipefail

candidate_dir="$GITHUB_WORKSPACE/candidate"
scratch="$RUNNER_TEMP/m2-public-model"
branch="pilot/issue-$PILOT_ISSUE"
image="ollama/ollama@sha256:6f5589597ef2cd6abb94cd34221ef46a880a4c5393973a646979e7804eb8b573"
model="qwen3:4b"
model_manifest="359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7"
opencode_release="v2.4.1"
opencode_checksum="9ddd18e3faf64eaeccf6a0fcbc96a5c7a14520ae5fd5b61e5be51d894f478b47"

[[ "$GITHUB_REPOSITORY" == msaltnet/issue-stage ]]
[[ "$PILOT_ISSUE" =~ ^[1-9][0-9]*$ ]]
[[ "$PILOT_REVISION" =~ ^[0-9a-f]{64}$ ]]
[[ "$PILOT_BASE" =~ ^[0-9a-f]{40}$ ]]

observe() {
    mkdir -p "$scratch"
    cd "$candidate_dir"
    test "$(git rev-parse HEAD)" = "$PILOT_BASE" ||
        test "$(git rev-parse HEAD^)" = "$PILOT_BASE"
    test "$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq .object.sha)" = "$PILOT_BASE"
    gh api "repos/$GITHUB_REPOSITORY/issues/$PILOT_ISSUE" > "$scratch/issue.json"
    python3 -B - "$scratch/issue.json" <<'PYTHON'
import hashlib
import json
import os
import sys
from pathlib import Path

issue = json.loads(Path(sys.argv[1]).read_bytes())
revision = hashlib.sha256(json.dumps([issue["title"], issue["body"]]).encode()).hexdigest()
if issue["state"] != "open" or "pull_request" in issue or revision != os.environ["PILOT_REVISION"]:
    raise SystemExit("Issue changed")
PYTHON
    refs=$(gh api "repos/$GITHUB_REPOSITORY/git/matching-refs/heads/$branch" --jq 'length')
    test "$refs" = 0
    pulls=$(gh api --method GET "repos/$GITHUB_REPOSITORY/pulls" \
        -f state=all -f "head=${GITHUB_REPOSITORY_OWNER}:$branch" --jq 'length')
    test "$pulls" = 0
}

wait_for_model_server() {
    for _ in {1..30}; do
        if docker exec "$1" ollama list >/dev/null 2>&1; then
            return
        fi
        sleep 1
    done
    docker logs --tail 12 "$1"
    return 1
}

build() {
    cd "$candidate_dir"
    test "$(git rev-parse HEAD)" = "$PILOT_BASE"
    mkdir -p "$scratch/models" "$scratch/tools"
    local download="issue-stage-download-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
    local inference="issue-stage-inference-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
    trap "docker rm -f '$download' '$inference' >/dev/null 2>&1 || true" EXIT

    curl --fail --silent --show-error --location --max-time 150 \
        -o "$scratch/opencode.tar.gz" \
        "https://github.com/anomalyco/opencode/releases/download/$opencode_release/opencode-linux-x64.tar.gz"
    printf '%s  %s\n' "$opencode_checksum" "$scratch/opencode.tar.gz" | sha256sum -c -
    tar -xzf "$scratch/opencode.tar.gz" -C "$scratch/tools" opencode

    docker pull "$image"
    docker run -d --user "$(id -u):$(id -g)" -e HOME=/tmp --name "$download" --cap-drop ALL --security-opt no-new-privileges \
        -e OLLAMA_MODELS=/models -v "$scratch/models:/models" "$image" >/dev/null
    wait_for_model_server "$download"
    if ! docker exec "$download" ollama pull "$model" > "$scratch/pull.log" 2>&1; then
        tail -c 500 "$scratch/pull.log" | sed -E 's#https?://[^ ]+#registry#g'
        exit 1
    fi
    docker rm -f "$download" >/dev/null
    printf '%s  %s\n' "$model_manifest" "$scratch/models/manifests/registry.ollama.ai/library/qwen3/4b" | sha256sum -c -

    docker run -d --user "$(id -u):$(id -g)" -e HOME=/tmp --name "$inference" --network none --cap-drop ALL --security-opt no-new-privileges \
        -e OLLAMA_MODELS=/models -v "$scratch/models:/models:ro" "$image" >/dev/null
    wait_for_model_server "$inference"
    local pid
    pid=$(docker inspect --format '{{.State.Pid}}' "$inference")
    sudo nsenter -t "$pid" -n -- setpriv --reuid="$(id -u)" --regid="$(id -g)" --clear-groups \
        timeout 420 python3 -B "$GITHUB_WORKSPACE/control/.github/catalog_endpoint.py" &
    local endpoint=$!
    trap "kill $endpoint 2>/dev/null || true; docker rm -f '$inference' >/dev/null 2>&1 || true" EXIT
    cat > "$scratch/tools/opencode.json" <<'JSON'
{"model":"pilot/catalog","providers":{"pilot":{"package":"@opencode/ai/providers/openai-compatible","settings":{"baseURL":"http://127.0.0.1:11435/v1","apiKey":"local"},"models":{"catalog":{}}}},"permissions":[{"action":"*","resource":"*","effect":"deny"}]}
JSON
    docker exec "$inference" ollama list
    local prompt='Edit the following JSON catalog. Append "sample" as a new second string in the items array. Keep "default" as the first string. Increment the original count by one so it equals the new array length. Return just the edited object with keys count (integer) and items (list of strings).
{"count":1,"items":["default"]}
/no_think'
    timeout 360 docker run --rm --network "container:$inference" --cap-drop ALL \
        --security-opt no-new-privileges --tmpfs /work --workdir /work \
        -e HOME=/work -e OPENCODE_CONFIG=/tools/opencode.json \
        -e DISABLE_AUTOUPDATE=true -e OPENCODE_DISABLE_MODELS_FETCH=true \
        -v "$scratch/tools:/tools:ro" --entrypoint /tools/opencode "$image" \
        --standalone run --model pilot/catalog "$prompt" > "$scratch/proposal.txt"

    python3 -B - "$scratch/proposal.txt" <<'PY'
import json
from pathlib import Path
import sys

def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise SystemExit("Duplicate proposal keys")
    return result

raw = Path(sys.argv[1]).read_bytes()
if len(raw) > 4096:
    raise SystemExit("Proposal is too large")
text = raw.decode("utf-8").strip()
lines = text.splitlines()
if len(lines) >= 3 and lines[0] in ("```", "```json") and lines[-1] == "```":
    text = "\n".join(lines[1:-1])
proposal = json.loads(text, object_pairs_hook=unique_object)
if (type(proposal) is not dict or set(proposal) != {"count", "items"}
    or type(proposal["count"]) is not int or type(proposal["items"]) is not list
    or not all(type(item) is str for item in proposal["items"])):
    raise SystemExit("Invalid catalog proposal")
Path("fixtures/m2-catalog.json").write_text(json.dumps(proposal) + "\n")
PY

    git config user.name "Issue Stage Public Pilot"
    git config user.email "pilot@example.invalid"
    git switch -c "$branch"
    git add -- fixtures/m2-catalog.json
    git commit -m "Add a synthetic catalog item with OpenCode"
    test "$(git diff-tree --no-commit-id --name-only -r HEAD)" = fixtures/m2-catalog.json
    git show HEAD:fixtures/m2-catalog.json | python3 -B -c '
import json, sys
catalog = json.load(sys.stdin)
print("Checked catalog:", json.dumps(catalog))
if catalog != {"count": 2, "items": ["default", "sample"]}:
    raise SystemExit("AC-1 failed")
print("AC-1 passed")'
    python3 -B -m unittest discover -s tests -q
    git bundle create "$scratch/pilot.bundle" "$branch" "^$PILOT_BASE"
}

report() {
    cd "$candidate_dir"
    local candidate
    candidate=$(git rev-parse HEAD)
    test "$(git bundle list-heads "$scratch/pilot.bundle")" = "$candidate refs/heads/$branch"
    printf 'PILOT_RUN_ID=%s\nPILOT_REVISION=%s\nPILOT_BASE=%s\nPILOT_CANDIDATE=%s\nPILOT_CHECK=AC-1 PASS\n' \
        "$GITHUB_RUN_ID" "$PILOT_REVISION" "$PILOT_BASE" "$candidate"
    printf 'PILOT_ENGINE=OpenCode %s + Ollama %s\n' "$opencode_release" "$model"
    printf 'PILOT_BUNDLE=%s\n' "$(base64 -w 0 "$scratch/pilot.bundle")"
}

case "${1:-}" in
    observe) observe ;;
    build) build ;;
    report) report ;;
    *) exit 2 ;;
esac
