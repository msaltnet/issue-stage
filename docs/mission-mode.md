# Mission Mode — design-first long-running delivery contract

> 2026-12-16 · Proposed behavior; **not yet implemented**.

## Purpose and boundaries

A **Mission** is a **parent Git Issue** that owns the intended outcome, approved design/implementation plan, dependency-linked child Issues, budget and integration acceptance criteria. It is not a second Task DB or a long-lived single Agent session.

A Mission turns vague intent into a defensible, verified deliverable by repeatedly selecting and executing **bounded Issue Mode steps**. The parent Mission tracks what remains to complete the product; child Issues track specific work with independent quality gates.

## Mission lifecycle

~~~mermaid
flowchart TD
  A[Mission Idea] --> B[Discover & clarify]
  B --> C[PRD/TRD/test strategy + child plan]
  C --> D{Independent design review + Director approval?}
  D -->|Revise or questions| B
  D -->|Approved revision| E[Execute dependency-ready child Issues]
  E --> F{More authorized children or blockers?}
  F -->|More eligible work| E
  F -->|New scope needed| G[Needs Input / change approval]
  G --> C
  F -->|All children verified| H[Integrated candidate at pinned SHA]
  H --> I[Integration review + UT/E2E/Docs]
  I -->|Fail| E
  I -->|Pass on same SHA| J[Mission Verified]
  J --> K[Director exact-SHA approval + merge confirmed]
  K --> L[Mission Done]
~~~

The parent Mission **must not automatically move to Ready for code execution** merely because an Agent has written planning documents. The Director approves the reviewed PRD/TRD, interface/architecture decisions, child graph, accepted change paths, budgets and specific version.

## Planning outputs (minimum)

1. **PRD**: user story, primary/edge-case behavior, non-goals, measurable Mission acceptance criteria.
2. **TRD / architecture**: current system constraints, data/API/contracts, migration considerations, security/privacy/operability.
3. **Test strategy**: fixed UT/E2E/Docs checks plus product-wide acceptance at integration SHA, fixtures, test environments and quality baselines.
4. **Dependency graph**: child Issue IDs, prerequisite states, integration sequence, parallel-safe branches, quality gate for each.
5. **Execution envelope**: allowed repositories/paths, CI/LLM model permission, concurrency, night window, token/time/cycle budgets, retry/stop conditions.
6. **Design review**: independent concerns and human decision at specific design Commit/Issue revision.

Do not silently expand acceptance criteria or create executable child tasks based on a planner's unapproved suggestions.

## How the Night Loop continues without a large service

Each bounded CI execution must:

1. Load the latest parent Issue, approved design revision, child Issue/PR/CI state, current integration refs, repo instructions and available night capacity.
2. Validate the grant, budget, dependency graph, missing inputs, prior failure reports and collision/duplicate-writer conditions.
3. Choose **one bounded action per child Run**. Multiple independent children may be scheduled at once within global/model/project budgets.
4. Run the approved CLI via the existing isolated CI executor.
5. Save the run's decision, candidate SHA, AC evidence, errors/risks and remaining work to Issue/PR/CI, with a concise Mission checkpoint comment.
6. Exit. The **next** execution re-evaluates the whole Mission; it does not trust the previous Agent's unfinished conversational context.

If no work is eligible, terminate cleanly as WAIT or NEEDS_INPUT rather than repeatedly calling an LLM. When capacity metrics are missing, fail closed.

## Sequential dependencies before merge

**Verified is not Done.** A child may be fully reviewed and verified before its protected-base PR is merged, either by a human or under the [delegated merge rules](quality-gates.md#위임된-병합). The next child can depend on verified code only through a **pre-approved isolated integration method**.

Initial design choices for implementation evaluation:

- **Mission integration branch and Draft PR**: serial child modifications/checkpoints on a dedicated branch, one writer; later modifications trigger new integration verification on the final SHA.
- **Stacked Draft PRs**: later child branches explicitly based on exact verified predecessor commits, with a known rebase/merge approval order.

MVP may choose one method based on actual CI/Git constraints, but **must not claim a protected base contains an unmerged predecessor**. A branch strategy is part of the approved Mission plan. Child-level checks are evidence of child work; **Mission-level checks MUST run again on the final integrated SHA**. No automatic merge of the final integrated delivery and no automatic deploy. A child PR may merge automatically only under the delegated merge rules.

## State and quality model

Child Issue: **Idea → Ready → Implemented → Reviewed → Verified → Done**, with Blocked as independent exception; UT/E2E/Docs checks parallelize after Reviewed.

Mission: **Idea → Designing → Plan Approved → Executing → Integration Verification → Verified → Done**, with Blocked/Needs Input as independent flags. A phase marker and a human authorization record are not interchangeable.

Mission "Verified" means:
- All required child work is accounted for and verified (or an explicitly approved scope revision records removals).
- Implementation is combined into a reproducible final candidate SHA.
- All Mission ACs are mapped to evidence on that combined candidate; integration independent review and **UT + E2E + Docs all PASS at the exact integrated SHA**.
- Remaining blocker/unknown count is zero for mandatory checks, all required compatibility/security checks pass, and Issue/PR/Docs reports are linked.

Mission Done requires **human approval + confirmed merge of the exact approved delivery ref**, not merely a reviewer PASS or a green CI check.

## Morning report content

- Mission Goal and approved Design/Plan revision
- Final integration branch + candidate SHA (or "not ready")
- Each child Issue Stage, PR, verification status, blocked dependency
- Last-night completed work, new test/QA evidence and measured delta against baseline
- Model/CI resource use, halted/failed/retried runs and remaining budgets
- Director questions, design change proposals, decisions required and next safe action

**Do not confuse** number of issues closed, tokens spent or elapsed night hours with product quality. See [Quality Gates](quality-gates.md), [Night Shift](night-shift.md), [Run Contract](run-orchestration-contract.md).
