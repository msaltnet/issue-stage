# Run Summary — one auditable update per Execution

> 템플릿은 Issue Comment에 사용할 실행 결과 요약이다. 모든 결과는 CI/PR 링크와 일치해야 한다. 실행 중 실패해도 종료 또는 중단 사유를 보고한다.

## DS Studio Execution

| Field | Value |
| --- | --- |
| Run ID | [CI provider run ID / unique execution ID] |
| Project / Issue | [repo#issue] |
| Approved Issue revision | [digest] |
| Decision | [IMPLEMENT/FIX/VERIFY/REVIEW/REPORT/WAIT/NEEDS_INPUT/NEEDS_REVIEW/STOP] |
| Why this step | [current snapshot evidence and priority] |
| Before PR HEAD | [commit SHA or none] |
| After PR HEAD | [commit SHA or no change] |
| Engine | [OpenCode/Claude Code/CI-only; approved model profile] |
| Attempt / remaining budget | [bounded count] |
| Result | [SUCCESS/FAILED/BLOCKED/INTERRUPTED/UNKNOWN] |

## What happened

[짧게 실제 수행한 단계와 파일/테스트 변경. 완료되지 않은 부분은 추정하지 않음.]

## Quality Gate status

| Gate | PASS / FAIL / PENDING / UNKNOWN | Evidence |
| --- | --- | --- |
| G0 Approved Issue + Scope | [ ] | [link/digest] |
| G1 Acceptance Criteria mapping | [ ] | [AC evidence link] |
| G2 Required CI checks | [ ] | [CI checks and SHA] |
| G3 No regression / no gaming | [ ] | [baseline + scan] |
| G4 Independent review | [ ] | [reviewer check] |
| G5 Same candidate SHA | [ ] | [PR HEAD + checks] |
| G6 Audit summary complete | [ ] | [this report + CI link] |

**Missing/UNKNOWN ≠ PASS.** G0~G6가 모두 PASS가 아니면 Needs Review로 전환 금지.

## Links and next action

- CI Run / Logs / Artifacts: [access-controlled links]
- Draft PR: [link]
- Reusable Docs PR: [optional]
- Blockers and questions for Director: [if any]
- Proposed next step: [hint only; no new authorization]

**Idempotency**: 같은 Run ID의 기존 Comment를 readback하고 업데이트한다. 중복 댓글이나 불명확한 원격 쓰기의 무한 재시도를 금지한다.

**Confidentiality**: 사내 원본 프롬프트, 토큰, 비밀정보, 고객 데이터, 민감 로그를 댓글에 복사하지 않는다.
