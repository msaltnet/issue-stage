# PR Template — Evidence-first Quality Review

> 코드 변경 후보가 사람에게 검토를 요청하기 전에 정확한 HEAD SHA의 객관적 증거를 준비한다.

## Linked approved Issue

- Project / Issue: [link]
- Approved revision digest: [value]
- Scope / allowed paths: [list]
- Candidate commit SHA: [exact SHA]
- Implementation Run IDs: [links]

## What changed and why

[사용자 Goal 관점의 간결한 변경 설명. 의도하지 않은 변경/리스크를 숨기지 않음.]

## Acceptance Criteria verification

| AC | Required? | Method | Evidence (same SHA) | Status |
| --- | --- | --- | --- | --- |
| AC-1 | yes | [test] | [CI link] | PENDING |
| AC-2 | yes | [test] | [CI link] | PENDING |
| AC-3 | yes | [scan/review] | [check/reviewer] | PENDING |

## Parallel verification barrier (required before Verified)

All results must reference **the same current PR HEAD SHA**.

| Subcheck | Status (not PASS until verified) | Candidate SHA | CI Run / evidence |
| --- | --- | --- | --- |
| **UT Verified** | PENDING | [current SHA] | [UT check URL] |
| **E2E Verified** | PENDING | [current SHA] | [E2E check URL] |
| **Doc Verified** | PENDING | [current SHA] | [Docs check URL] |

**Promotion rule:** Reviewed → Verified ONLY when all three checks PASS, independent reviewer and mandatory checks remain PASS, and PR HEAD still equals the verified SHA. Doc verification must explicitly check documentation relevance even if no update was needed. A new commit invalidates all previous checks and Reviewer for MVP.

## Mandatory Quality Gates

- [ ] G0 승인 Issue revision / Scope 최신 확인
- [ ] G1 모든 필수 AC별 재현 가능 증거
- [ ] G2 빌드·Lint·유닛/통합·필수 Checks PASS
- [ ] G3 Baseline 회귀 없음 / 테스트·Gate 삭제/약화 없음
- [ ] G4 독립 Reviewer 검토 완료 / 해결 안 된 필수 지적 0
- [ ] G5 모든 증거가 **현재 PR HEAD SHA**와 일치
- [ ] G6 Issue 실행별 Run Summary / CI 링크 / 잔여 위험 기록 완료

## Test / Review / Security summary

- Tests actually executed: [specific command/check run]
- Tests not executed and why: [none or explain; required tests not run means NOT READY]
- Independent reviewer & result: [link]
- Security/privacy/compatibility risks: [remaining risks]
- Regression against pinned baseline: [evidence]

## Documentation

- Docs changed: [link or not required]
- Reusable knowledge/decisions captured: [link or not required]

## Mode-specific final review

- Mode: [Issue / Mission]
- For **Issue Mode**: all mandatory child AC evidence and reviewer/UT/E2E/Docs results match the current PR HEAD.
- For **Mission Mode**: link the **parent Mission Issue**, approved design/plan revision, required child Issue evidence, approved integration strategy, and **final combined candidate SHA**. Product-level Mission ACs, independent integration review, UT/E2E/Doc checks must PASS **again on that combined SHA**.
- No automatic deploy, and no automatic merge outside the [delegated merge rules](../docs/quality-gates.md#위임된-병합), even if Issue/Mission has reached Verified. A real confirmed merge is required for Done.

## Human decision

- Gate result: **NOT READY** until all G0~G6 PASS.
- Needs Review at exact SHA: [current verified SHA]
- Merge approval: **separate explicit human decision required**.
- Deploy approval: **separate explicit human decision required**.

This template does not permit automatic merging, deploying, or closing the linked Issue just because a PR exists.
