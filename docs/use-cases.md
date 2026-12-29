# Issue Stage — Two primary scenarios

> This document describes product goals. For runnable examples and current limits, see [Getting started](getting-started.md) and the [GHES polling runner](ghes-runner.md).

## One product, two entry points

| | **Issue Mode** | **Mission Mode** |
| --- | --- | --- |
| Input | A scoped bugfix, enhancement, refactor, or quality Issue | A product/feature outcome that needs requirements and design |
| Unit of work | One approved Issue and its PR/evidence | One parent Mission Issue, approved design docs, a dependency-ordered set of child Issues |
| Director decides | Goal, Scope, ACs, priority, budget, exact-commit merge approval | Mission outcome, design/plan approval, authorized task set, budget, integration acceptance and final merge |
| Orchestration | Decide the next stage for one Issue on each execution | Decide the next eligible child Issue/phase from current Mission plan and fresh Git state |
| Execution | Implement → Review → UT/E2E/Docs fan-out → Verified | Discover → Design → Approve plan → Repeated Issue Mode on dependency graph → Integrate & Verify |
| Time horizon | One or several bounded CI executions | Many bounded executions over a night or multiple nights |
| Output | Draft PR with AC-mapped same-SHA evidence | Design PR(s), Issue plan, integrated candidate, final Mission evidence & morning brief |
| Done | Human-approved or [delegated](quality-gates.md#위임된-병합) merge confirmed | Mission integration gate + human-approved final merge confirmed |

**Common contract:** Issue/PR/CI/Docs are the durable record; each execution re-reads them, runs one bounded step and writes a run summary. Agents suggest tasks and produce artifacts; deterministic policy and human approvals authorize execution and transitions.

## Scenario A — Issue Mode: targeted change with strict QA

Example: "An API returns a wrong validation error for an invalid request."

1. **Create Idea**: write a Git Issue using [Issue Template](../templates/issue.md); identify allowed paths, expected behavior, reproducible AC-1/AC-2/AC-3.
2. **Refine → Ready**: clarify requirements, fix verification methods and baseline, record authenticated Director approval for that exact revision.
3. **Implement**: Developer produces commits and a Draft PR; basic build/test succeeds → **Implemented**.
4. **Independent review**: Reviewer assesses current PR SHA, requirements and security; review PASS → **Reviewed**.
5. **Parallel verification**: independently run **UT**, **E2E**, and **Docs** checks on **the same current SHA**. Each produces PASS/FAIL/PENDING/BLOCKED/STALE plus CI evidence. All three PASS + valid reviewer/mandatory CI + AC coverage → **Verified**.
6. **Human decision**: Director reviews the actual candidate SHA and authorizes merge, unless the operator delegated it and every [delegated merge condition](quality-gates.md#위임된-병합) holds; after merge is confirmed → **Done**.
7. **On failure**: preserve findings in Issue/PR/CI; fix within approved Scope, invalidate stale checks and rerun review + all three checks. If blocked, keep the last stage and record why.

**Acceptance:** A single unverified/missing result cannot promote the Issue. The Agent cannot mark its own output Done.

## Scenario B — Mission Mode: design carefully, then build over a night

Example: "Create a usable natural-language photo-search feature for an existing app."

1. **Create Mission Idea**: parent Issue using [Mission Template](../templates/mission.md) with outcome, constraints, target repos, success evidence and night budget. A short, vague goal **is not an authorization to implement**.
2. **Discover and Design**: separate Planning/Architecture/Research roles propose requirements, PRD, TRD, data contracts, risks, alternatives, test strategy, acceptance criteria and a task dependency graph. Store reviewed durable design in Docs through PRs, not transient agent chat.
3. **Design Gate**: an independent reviewer checks feasibility, completeness, safety, operability and verifiability; Director approves **versioned design + scope + child Issue plan + execution limits**. Until approved, the Mission remains in planning and no code-writing child work starts.
4. **Prepare children**: create approved child Issues, each with Scope/AC, a designated verification approach and dependency references. An agent may propose additional children, but such a proposal is not automatically executable.
5. **Night Loop**: on **each bounded CI execution**, reload parent Mission + approved plan + child Issues + PRs + Checks + Docs and capacity; pick the next dependency-ready child. Independent child Issues may run in parallel; dependent ones run sequentially. Record a per-run summary and a cumulative Mission progress update.
6. **Unmerged dependency handling**: a verified child is **not** automatically merged unless the project allows delegated merges. A successor may use its pinned, verified candidate only via an **explicitly approved isolated integration strategy** (e.g., a Mission integration branch / stacked draft PRs), with one writer and fresh checks. Without a verified integration strategy it must WAIT; do not pretend unmerged code is already on the protected base branch.
7. **Integrate and verify**: individual child PASS is insufficient. Run full Mission-level UT/E2E/Docs, independent integration review and end-to-end acceptance on the **final combined SHA**. Changing the combined SHA invalidates the previous Mission-level checks.
8. **Morning Brief / Delivery**: show design decisions, child status, implemented behavior, exact commit(s), tests/evidence, risks and blocked decisions. Director approves the precise delivery version and merge; only then Mission → Done.

**Acceptance:** Night work yields a verifiable integrated deliverable or a truthful checkpoint/report (never an unsupported claim of a completed product). The Mission remains incomplete when a mandatory child, design gate or integration check is missing.

## Shared Issue stage & verification state

~~~text
Idea → Ready → Implemented → Reviewed → Verified → Done
                           ↳ UT / E2E / Docs  (parallel fan-out; all PASS for same SHA)
Any stage may be Blocked; blocker is an exception flag, not a lost workflow stage.
~~~

UT/E2E/Docs are **three independent verification outcomes**, not three sequential main stages. For a Mission, the same gate applies again to the **integrated output**.

## Why both modes use the same engine

- One approval model and one evidence-first Definition of Done.
- The Mission coordinator only selects **which child Issue or phase is next**; the Issue state machine still determines how that child becomes Verified.
- A Mission is a **parent Issue plus Git documents and linked child Issues**, not a new persistent Task DB or bespoke agent framework.
- Git Issues/PRs/CI/Docs preserve state across process termination; long-running work consists of many bounded, repeatable executions.

See [Getting Started](getting-started.md), [Mission execution contract](mission-mode.md), [Quality Gates](quality-gates.md) and [Night Shift](night-shift.md).
