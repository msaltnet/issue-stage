# Mission — outcome, reviewed design, approved execution plan

> Parent **Git Issue** template for **Mission Mode**. It is a draft until the Director approves its **exact** design and plan revision. Use public-safe examples in the reference repository and keep private material in its authorized environment.

## 1. Outcome / Why

- Mission name: [feature or product]
- User outcome: [what the user will actually be able to do]
- Key scenario: [specific end-to-end demonstration]
- Success metric: [observable value and acceptance threshold]
- Target project repositories: [allowlisted approved repos only]

## 2. Constraints / Non-goals

- Current system and assumptions: [non-secret summary]
- Allowed code areas / repos: [paths and ownership]
- Excluded scope: [what the agents must not do]
- Security, privacy, performance, compatibility and accessibility constraints: [checkable criteria]

## 3. Mission Acceptance Criteria (product-level)

| ID | Product outcome / constraint | How to verify on FINAL combined SHA |
| --- | --- | --- |
| M-AC-1 | [actual end-user behavior] | [end-to-end scenario/test] |
| M-AC-2 | [compatibility / performance] | [contract/benchmark on pinned environment] |
| M-AC-3 | [documentation / operational readiness] | [Doc check, example command, independent review] |

**Passing child Issue tests alone does not satisfy Mission acceptance.**

## 4. Design PRs & review

- PRD/requirements document PR + revision: [link/SHA]
- TRD/architecture/interface contract PR + revision: [link/SHA]
- Test & integration strategy PR + revision: [link/SHA]
- Risks and alternative choices: [link]
- Independent design reviewer / result: [who, what, review SHA]
- **Design Gate: PENDING until independent review and Director approval**

## 5. Child Issue Plan (dependency graph)

| Child | Goal / allowed scope | Depends on | Required gate | Priority |
| --- | --- | --- | --- | --- |
| #101 | [index/core] | none | Verified | high |
| #102 | [API] | #101 | Verified + approved integration ref | high |
| #103 | [UI] | #102 | Verified + approved integration ref | medium |

- Parallel-safe tasks: [which can run together without same-files/repo collisions]
- Integration strategy: [approved mission branch / stacked Draft PRs / WAIT until decided]
- Unapproved proposed follow-up Issues: [proposal only; not automatically executable]

## 6. Night & resource envelope

- Approved nightly window / timezone: [or no night operation]
- Max CI active jobs / per-model concurrency: [limits]
- Max execution attempts, time and tokens: [hard bounds]
- Capacity policy and stop/hold behavior: [config / evidence]
- Recovery plan after interruption: [read current Issue/PR/CI, do not replay writes blindly]

## 7. Human authorization (exact version)

- Director / authenticated identity: [record]
- Approved parent Issue revision digest: [digest]
- Approved PRD/TRD/test plan SHA(s): [SHAs]
- Approved child Issue list / graph and integration ref policy: [digest]
- Approved Scope, budget, allowed model/CI environment: [versioned record]
- Approval timestamp / expiry: [record]

**No design approval means no executable child work.** New Scope, added children, changed acceptance criteria or widened security permissions require a new human authorization.

## 8. Progress & final delivery

- Design phase: [Idea / Designing / Plan Approved]
- Execution status: [Executing / Blocked / Paused / Integration Verification]
- Latest Mission checkpoint: [linked run reports]
- Integrated candidate PR and exact SHA: [link / SHA]
- Integration review: [PASS / FAIL / PENDING + evidence]
- UT Verified: [PASS / FAIL / PENDING + check on FINAL SHA]
- E2E Verified: [PASS / FAIL / PENDING + check on FINAL SHA]
- Doc Verified: [PASS / FAIL / PENDING + check on FINAL SHA]
- Director's approval of precise delivery SHA: [pending / granted]
- Confirmed merge(s): [refs or pending]
- Mission Stage: [Verified only after all required integration gates; Done only after approved merge]

Store individual runs as child Issue comments / CI artifacts. Summarize durable progress in the parent Mission using [Mission Report](mission-report.md).
