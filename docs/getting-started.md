# Getting Started — Issue Mode & Mission Mode

> The templates support manual GitHub operation. The M1 CLI evaluates local synthetic snapshots. The M2 rehearsal uses local synthetic commits and mock PR records. The [Issue Mode MVP](issue-mode-mvp.md) adds one bounded synthetic shift and a read-only PR queue. Live multi-repository execution and provider telemetry remain planned.

## 0. Repository roles and preparation

- **issue-stage (this repository)**: product design, contracts, Markdown templates, and the M1 dry-run CLI. It is also included as an **optional Git submodule of msalt-studio**.
- **Execution repositories**: use the project's approved Git, Issue, PR, and CI services. Select hosted or self-managed runners and models according to the project's data and access policy.
- **Public reference repository**: use non-sensitive examples. Keep private source, URLs, credentials, Issue text, and logs within their authorized environment.

Read the [Use Cases](use-cases.md), [Issue contract](../templates/issue.md), [Mission contract](../templates/mission.md), [Verification barrier](verification-fanout.md) and [Security](security.md).

If you want the design files locally:

~~~sh
git clone https://github.com/msaltnet/issue-stage.git
# Alternatively, inside an existing msalt-studio checkout:
git submodule update --init issue-stage
~~~

From the Issue Stage checkout, run M1 locally with Python 3.11 or later:

~~~sh
python3 -B -m issue_stage plan fixtures/portfolio.json
python3 -m unittest discover -s tests -v
~~~

The command reads a synthetic snapshot and prints two lists in JSON. `decisions` shows the next step or why each issue is held. `run_plans` contains only candidates admitted under the available capacity, including their expected PR HEAD and approved revision. The sample selects `example/beacon#1` for verification, `example/atlas#1` for review, and `example/canopy#1` for implementation.

The allowlist defaults to `allowlist.json` beside the snapshot. Use `--allowlist PATH` to supply it explicitly. Snapshot age is evaluated against the fixture's declared evaluation time. A stale Issue approval or a check bound to a different revision or HEAD holds the candidate. Malformed or stale snapshots print a `STOP` result and exit with status 2. The command makes no network requests, starts no agents, and changes no Issue or PR.

The [M2 pilot guide](m2-pilot.md) shows how to repeat the fake-CI run and what evidence to collect in an approved target environment.

## 1. Try Issue Mode **today**, manually

1. In the **approved target project repository**, open an Issue; copy [Issue Template](../templates/issue.md). Write a small measurable outcome, explicit allowed paths and AC-ID/test evidence. Set stage **Idea** in a Project field or agreed label convention.
2. Clarify missing expectations. When the Director has approved the exact Issue requirements, record the approver/revision and switch stage to **Ready**. A label or a bot comment by itself does not prove approval.
3. Choose an approved isolated development environment. A human can call a permitted OpenCode/Claude Code CLI manually and create a Draft PR linked to the Issue. Observe the code/tests; mark **Implemented** only if its entrance criteria hold.
4. Arrange an **independent review** of the exact PR HEAD SHA. If accepted, record the evidence and mark **Reviewed**.
5. Run **UT, E2E and Docs checks independently** against that same SHA. Use your repository's existing CI if available. Record PASS/FAIL/UNKNOWN and each check's URL/ID in the PR using [PR Template](../templates/pr.md). Missing/unavailable checks are **not PASS**.
6. Re-check the current PR HEAD and approval revision. If all three plus the independent review and mandatory checks are valid, an **authorized human** may mark Verified in this manual pilot.
7. After exact-SHA final approval and an actual merge, set **Done**. Use [Run Summary](../templates/run-report.md) to record evidence and outstanding risks.

Manual stage setting in this pilot is **not the proposed machine-enforced production gate**. Do not automate any merge/deployment until an implementation has proven the approvals, SHA binding and policy checks.

**Result:** one auditable Issue and a reviewed PR, even before IssueStage automation exists.

## 2. Try Mission Mode **today**, manually

1. Create a **parent Mission Issue** using [Mission Template](../templates/mission.md). Start with desired product behavior, target repo(s), exclusions, a demonstrable success scenario and night/effort limits.
2. Prepare a Design PR with a small **PRD**, **TRD/architecture**, interface changes, risk decisions, test strategy, integration plan and a dependency-ordered child Issue checklist.
3. Ask a reviewer to independently challenge the design. The Director records **design/plan approval at a specific revision**; before this, child Issues remain non-executable proposals.
4. Create and link the authorized child Issues using [Issue Template](../templates/issue.md). Add concrete dependencies ("#child2 depends on #child1") and AC mappings to parent Mission goals.
5. Work through eligible child Issues using the manual Issue Mode procedure. **Independent children can be done in parallel; dependent children require a verified predecessor.** If that predecessor is unmerged, explicitly decide on a safely isolated integration branch/stacked Draft PR setup or WAIT.
6. Do not report the Mission as Verified merely because its child Issues are Verified. Review the **combined code at a pinned integration SHA**, run the Mission's full UT/E2E/Docs and end-to-end acceptance, and preserve those results.
7. Add a Mission summary comment using [Mission Report](../templates/mission-report.md): completed/incomplete children, final SHA and evidence, risks, next decisions.
8. The Director separately approves the final delivery SHA and merge; mark Mission Done only after the actual required merge(s) are confirmed.

**Result:** a design-backed deliverable with traceable work breakdown, or an honest partial checkpoint ready to resume.

## 3. Intended automated workflow (**planned, not runnable yet**)

### Issue Mode

~~~text
Approved Issue → CI trigger
 → refresh Issue/PR/Checks/Docs + permissions
 → pick next bounded stage
 → execute approved CLI in isolated CI job
 → post Issue Run Summary + Draft PR + CI evidence
 → independent Reviewer, UT/E2E/Docs parallel fan-out
 → promote Verified only on strict fan-in
 → await human merge approval
~~~

### Mission Mode / Night Loop

~~~text
Approved Mission + Design/Plan revision + child Issue DAG
 → night trigger + capacity admission
 → re-read all Mission/child/PR/CI/Docs state
 → choose one or more eligible child steps within budgets
 → run bounded jobs; save evidence and progress to Git
 → repeat on next trigger/session (not one 8-hour conversation)
 → integrated full QA at final combined SHA
 → morning report + human final decision
~~~

## 4. Operator checklist

- Is this an **Issue** (a scoped change) or **Mission** (an outcome requiring design + multiple issues)?
- Are Objective, Scope, every mandatory AC, test method, approval revision and budget explicit?
- Can an agent work safely in the allowed repo/branch without gaining extra permission?
- Is the next step truly eligible, with current PR SHA and CI/Reviewer data checked?
- Will the run write a reproducible summary to Issue and evidence to PR/CI?
- For a Mission, is the design/child plan approved and the integration strategy explicit?
- For final delivery, do **all** mandatory checks pass at the **same current SHA** and has a human approved merge?

## 5. What is available vs. planned?

| Capability | Current repository | Future implementation target |
| --- | --- | --- |
| Architecture, quality gate & templates | Available as Markdown | Maintain as reference docs |
| Portfolio planning | Read-only CLI for synthetic snapshots | Collect approved live Git/CI observations |
| M2 Issue to Draft PR | Fake CI run with a real local synthetic commit | Run against an approved Git/CI target and record a real Draft PR |
| Open a Git Issue, PR, run existing CI | Manual in approved target repo | Integrate and orchestrate automatically |
| Stage machine and parallel verification | Written contract only | Policy-enforced state transitions and CI checks |
| Independent Issue Mode | Documented manual workflow | CI-driven Agent runs |
| Long-lived Mission Mode / night continuation | Documented manual workflow | Automated planning, dependency scheduler, checkpoints and morning briefing |
| Agent and model integration | Fixed synthetic change in the public pilot | Approved isolated execution and provider capacity checks |

Next steps for implementation: [Roadmap](roadmap.md).
