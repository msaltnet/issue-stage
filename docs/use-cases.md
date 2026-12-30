# Issue Stage — Two primary scenarios

> This document describes product goals. For runnable examples and current limits, see [Getting started](getting-started.md) and the [GHES polling runner](ghes-runner.md).

## One product, two entry points

| | **Issue Mode** | **Mission Mode** |
| --- | --- | --- |
| Input | A scoped bugfix, enhancement, refactor, or quality Issue | An outcome that needs several pull requests, described in one Issue |
| Unit of work | One approved Issue and its PR/evidence | One Mission Issue and the child Issues the agent creates for it |
| Director decides | Goal, Scope, ACs, priority, budget, exact-commit merge approval | Outcome, overall Scope, integration ACs, design decisions, child Issue limit, final approval and merge |
| Orchestration | Decide the next stage for one Issue on each execution | When no child is open, decide the next child Issues from the Mission text and the merged code |
| Execution | Implement → Review → UT/E2E/Docs fan-out → Verified | Approve Mission Issue → repeated Issue Mode on the Mission branch → verify the combined result |
| Time horizon | One or several bounded CI executions | Many bounded executions, over several days if needed |
| Output | Draft PR with AC-mapped same-SHA evidence | Child Issues and PRs, and one Draft PR with the combined change |
| Done | Human-approved or [delegated](quality-gates.md#위임된-병합) merge confirmed | Integration gate passed and a person's final merge confirmed |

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

## Scenario B — Mission Mode: approve once, review the combined result

Example: "Users can download their search results as a CSV file."

1. **Write the Mission Issue**: use the [Mission template](../templates/mission.md). Goal, the files the whole Mission may change, ACs for the combined result, non-goals and design decisions. Clarify until an agent could split the work without asking back.
2. **Design Gate**: a registered approver adds `human:mission` and `human:ready` to that Issue. Without this no child Issue is created. A later change to the text needs a new approval.
3. **Plan**: the agent outlines how it would split the work and decides whether an approver must confirm the plan first.
4. **Child Issues**: the agent proposes only work that can start now, and the runner validates and creates it inside the Mission Scope and the operator's `max_children`. Each child runs in Issue Mode and merges into the Mission branch, not into the base branch. When all are closed, the agent looks at the merged code and decides what is next.
5. **Questions**: a child that needs a person waits with `agent:planned`, `agent:needs-review`, or `agent:checked` when [a person has to merge it](label-approval.md#하위-issue). The Mission waits with it.
6. **Integrate and verify**: passing children are not enough. UT/E2E/Docs and an agent review run again on the **combined SHA**. Failures and requested changes become new child Issues. A new SHA invalidates the earlier results.
7. **Final decision**: the configured reviewer approves the exact combined SHA and a person merges it. The runner never merges this PR, whatever `auto_merge` says. Only then Mission → Done. Deployment is a separate human decision.

**Acceptance:** The result is a verified combined change waiting for a person, or a stopped Mission with the reason in a comment. It is never a claim of completion without that evidence.

## Shared Issue stage & verification state

~~~text
Idea → Ready → Implemented → Reviewed → Verified → Done
                           ↳ UT / E2E / Docs  (parallel fan-out; all PASS for same SHA)
Any stage may be Blocked; blocker is an exception flag, not a lost workflow stage.
~~~

UT/E2E/Docs are **three independent verification outcomes**, not three sequential main stages. For a Mission, the same gate applies again to the **integrated output**.

## Why both modes use the same engine

- One approval model and one evidence-first Definition of Done.
- A Mission only decides **which child Issues to create next**; the Issue state machine still determines how each child becomes Verified.
- A Mission is a **parent Issue plus linked child Issues**, not a new persistent Task DB or bespoke agent framework.
- Git Issues/PRs/CI/Docs preserve state across process termination; long-running work consists of many bounded, repeatable executions.

See [Getting Started](getting-started.md), [Mission execution contract](mission-mode.md), [Quality Gates](quality-gates.md) and [Night Shift](night-shift.md).
