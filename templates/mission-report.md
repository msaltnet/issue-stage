# Mission Progress / Morning Brief — example template

> One concise, traceable progress report in the **parent Mission Issue**, not a claim that the system already auto-generates such reports.

- Mission / approved design revision: [parent Issue, exact approval digest]
- Reporting window / timezone: [night window and actual run timestamps]
- Goal / current phase: [Idea / Designing / Plan Approved / Executing / Integration Verification / Verified / Done]
- Integration candidate: [Draft PR, exact HEAD SHA or none]
- **Overall result:** [verified delivery / partial progress / blocked / needs approval]

## Child Issues

| Issue | Stage | PR / last verified SHA | UT / E2E / Docs | Dependency / next action |
| --- | --- | --- | --- | --- |
| [#101] | [Verified] | [link/SHA] | [PASS/PASS/PASS] | [#102 can use approved isolated integration ref] |
| [#102] | [Implemented] | [link/SHA] | [PENDING/PENDING/PENDING] | [review] |
| [#103] | [Ready] | [none] | [not started] | [#102] |

## Integration quality — **final combined SHA only**

- Mission AC evidence coverage: [M-AC-1..N + evidence]
- Independent integration review: [status, exact SHA, URL]
- UT: [status, exact SHA, check link]
- E2E: [status, exact SHA, check link]
- Docs: [status, exact SHA, check link]
- Risks, missing/blocked tests: [never turn UNKNOWN into PASS]

## What was accomplished

[Specific commits, tests, documentation, measured quality changes and CI run links.]

## Director decisions needed

- [Design/scope/budget approval question]
- [Failed verification or integration strategy question]
- [Exact-SHA final merge approval, if truly ready]

## Next eligible action (proposal, **not** authorization)

[Single bounded step or WAIT/NEEDS_INPUT; include why and remaining budget.]

**Only after human approval and confirmed merge of the approved delivery can Mission be Done.**
