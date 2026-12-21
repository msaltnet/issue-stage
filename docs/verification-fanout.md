# Verification Fan-out / Fan-in — UT · E2E · Docs

**Status: design contract · 2026-12-16.** The [M3 guide](m3.md) describes the read-only evaluator and hosted PR checks. Remote stage transitions remain planned.

## Decision

After an independent **Reviewed** gate, a candidate PR is verified by **three independent checks running in parallel**:

- **UT Verified:** unit/contract/component tests, static analysis and any mandatory lightweight checks.
- **E2E Verified:** real end-to-end scenario/critical integration behavior in the configured isolated environment.
- **Doc Verified:** user/developer documentation, examples and interface contracts accurately reflect the candidate; commands/links/examples are checked where applicable.

A PR can transition to **Verified only when all three checks report PASS for the exact same current candidate commit SHA**, required CI checks are green, and the existing independent review is still valid for that SHA. A failed, missing, skipped, timed-out or stale verification is **not** a PASS.

## State machine: one stage + three concurrent checks

~~~mermaid
flowchart TD
    I[Idea] --> R[Ready]
    R --> M[Implemented]
    M --> RV[Reviewed]
    RV --> V[Verification in progress]
    V --> U[UT check]
    V --> E[E2E check]
    V --> D[Docs check]
    U --> J{ALL 3 PASS at same HEAD?}
    E --> J
    D --> J
    J -->|Yes + reviewer/CI valid| OK[Verified]
    J -->|No / incomplete| V
    OK --> H[Human approval + merge]
    H --> DONE[Done]
    V -->|Fix needed| M
    V -->|Missing environment / question| B[Blocked + saved stage]
~~~

**The Issue stage is Reviewed until the fan-in gate succeeds.** ut-verified, e2e-verified, doc-verified are **subcheck results**, not competing mutually-exclusive Issue stages. This avoids a single Stage field pretending three parallel activities happen sequentially. The UI can show three checkboxes or Check Runs for the subchecks.

## Status vocabulary

Each subcheck has:

- **PENDING:** queued but not started, or the candidate changed.
- **RUNNING:** started against a pinned candidate SHA.
- **PASS:** verifier completed successfully on that SHA, with immutable evidence.
- **FAIL:** deterministic test/assessment failed, with evidence.
- **BLOCKED:** environment, dependencies, secrets approval, or required information unavailable.
- **STALE:** the candidate PR HEAD, requirements version, or configured verification baseline moved.

**SKIPPED and UNKNOWN are not PASS.** A document change that is not needed still requires the Doc verifier to produce a PASS with a verified **no documentation change required** justification; never implicitly skip Doc verification. If E2E truly cannot run, hold BLOCKED and request a human policy decision; do not silently waive the mandatory gate.

## Atomic candidate identity

Every check result must bind to:

~~~yaml
verification:
  issue_ref: "example-org/repo#125"
  approved_issue_revision: "example-approval-digest"
  pr_ref: "example-org/repo#47"
  candidate_sha: "example-head-sha"
  check_type: "ut" # ut | e2e | docs
  status: "PASS"  # PENDING | RUNNING | PASS | FAIL | BLOCKED | STALE
  ci_run_id: "example-run-id"
  evidence: "check-run-or-access-controlled-artifact-ref"
  reviewed_candidate_sha: "example-head-sha"
~~~

Fields are illustrative; exact CI check API schema is decided during implementation.

### Fan-in predicate

- Issue approval revision is still valid and Scope/AC unchanged.
- PR is linked to that Issue, **current PR HEAD = candidate_sha**.
- Independent Reviewer PASS is tied to the same candidate_sha with no unresolved blocking feedback.
- All mandatory baseline/CI checks PASS at that SHA.
- UT, E2E and Doc verification statuses are each **PASS** at that SHA, from different CI jobs or isolated verifier runs, with evidence.
- AC-ID → verified evidence mapping is complete. The same test evidence may support multiple ACs when the mapping is explicit.

Only the central policy-controlled **state transition mechanism** may mark the Issue Verified. Neither Developer nor the individual UT/E2E/Docs Agent may self-promote it.

### SHA invalidation rule

Any code, test **or documentation change that moves the PR HEAD** invalidates prior approvals/CI/UT/E2E/Doc results for the new HEAD unless the system can prove an approved merge-queue-equivalent attestation. **MVP: always rerun Reviewer and all three checks** on a new HEAD, even if only documentation changed. This conservative rule prevents mixed-SHA approvals.

Changes to Issue Goal, Scope, AC or quality policy require **human reapproval of the revised Issue** before execution resumes.

## Failure routes and retries

| Outcome | Behavior |
| --- | --- |
| All three PASS, independent review still valid | Reviewed → Verified (fan-in) |
| UT FAIL | Remain Reviewed while evidence is recorded; create FIX task, go to Implemented when a change is needed |
| E2E FAIL | Same route, record scenario, environment, logs and reproduction |
| Doc FAIL | Same route, correct docs or code; after new SHA rerun all gates |
| BLOCKED, UNKNOWN, or missing verification | Hold at current stage with blocker reason, no promotion |
| Candidate HEAD changed during verification | Mark results STALE, abort promotion and re-orchestrate |
| Repeated failure / budget exhausted | Stop automatic attempts and request Director action |

Verification jobs may finish at different times; the fan-in operation reads **all latest results** for the expected SHA. It must do a final read of the PR HEAD and issue revision immediately before transition. Duplicate CI messages or retries must not cause repeated or contradictory state transitions.

## Where results are stored

- **Issue:** Stage (Reviewed/Verified), current verification summary (UT/E2E/Doc), blocker and Run IDs; maintain per-Execution comments.
- **PR:** current candidate SHA, three Check Runs + independent Reviewer + AC checklist and evidence links.
- **CI:** raw test commands, exit status, environment digest, logs/artifacts with access/retention controls.
- **Docs:** stable design and operational knowledge, updated by reviewed PR. Detailed per-run logs belong in CI, not growing Markdown pages.

This is intentionally **parallel within one Issue**, in addition to the broader Portfolio-wide concurrency of different Projects. Each verifier is independent and read-only toward the candidate by default; only the designated single Writer may change the PR.

## Acceptance tests for the implementation

1. Three verifier jobs start for the same pinned SHA, finish in different orders; exactly one Verified transition after the last PASS.
2. PASS/PASS/PENDING, PASS/FAIL/PASS, PASS/SKIPPED/PASS, PASS/BLOCKED/PASS never become Verified.
3. Old SHA PASS/PASS/PASS plus a new HEAD cannot become Verified.
4. Docs-only fix updates SHA; stale checks and Reviewer are rerun.
5. Reviewer fail/required CI fail despite three green subchecks blocks transition.
6. Duplicate or out-of-order result webhooks cannot bypass the barrier.
7. 3 simultaneous independent project Issues can each run their own fan-out safely under per-project/global resource quotas.
8. Failed or unavailable verification preserves evidence, stays non-Done, and surfaces action for Director.

**Engineering principle:** stage transitions are machine-validated; Agents provide evidence, never unilateral approval.
