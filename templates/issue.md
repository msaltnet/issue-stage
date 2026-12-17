# Issue Template — Director-owned Task Contract

> **샘플 양식**. 사람은 Issue 목표/범위/완료 조건을 작성하고 정확한 revision을 승인한다. Agent는 승인된 계약을 독단적으로 변경하지 않는다.

## Goal

[사용자가 기대하는 결과. 작업이 끝나면 어떤 동작/가치가 달라지는지]

## Mode & parent mission (optional)

- Mode: **Issue**
- Parent Mission Issue: [link, if this is a Mission child]
- Approved Mission plan revision: [digest, if applicable]
- Depends on: [verified child issue ref(s); an unmerged candidate additionally requires an approved isolated integration reference]

## Context & Constraints

[목표의 근거, 프로젝트에서 허용한 데이터 범위와 영향을 받는 구성요소. 자격증명은 지정된 비밀 저장소에서 관리.]

## Scope

- Repository: [approved project repo]
- Target branch: [approved base branch]
- Allowed paths: [explicit list]
- Out of scope: [non-goals, forbidden changes]
- Prohibited actions: merge, deploy, scope expansion without separate approval

## Acceptance Criteria (mandatory)

| ID | 필수 완료 조건 | 검증 방식 / 명령 / 기대 결과 |
| --- | --- | --- |
| AC-1 | [재현 가능한 핵심 기능] | [테스트 / 명확한 Evidence] |
| AC-2 | [기존 동작·호환성 회귀 없음] | [고정 CI, 비교 Baseline] |
| AC-3 | [보안·오류·경계조건] | [정적 분석/테스트/독립 리뷰] |

각 항목은 PASS/FAIL/UNKNOWN을 구분한다. **UNKNOWN은 PASS가 아니다.**

## Quality & Verification Policy

- Required CI checks: [build, lint, unit/integration, security...]
- Pinned baseline / reference: [SHA or reproducible environment]
- Independent reviewer required: yes
- Test/CI gate modification allowed: no (human reapproval required)
- Performance, UI, accessibility gates if relevant: [explicit checks]

## Scheduling & Budget

- Priority: [critical/high/normal/low]
- Dependencies: [specific approved Issue refs]
- Night shift allowed: [yes/no]
- Maximum implementation cycles: [bounded number]
- Maximum duration/tokens: [explicit limits]
- Resource/parallel constraints: [model/project quotas]

## Human Approval Record

- Approver: [authenticated Git identity]
- Approved Issue revision digest: [digest at approval]
- Approved Scope/AC/budget: [exact version reference]
- Validity/expiry: [if required]

**Label alone does not grant permission.** Work can begin only after the execution policy validates the authenticated approval for this Issue revision.

## Run Index (Agent-managed comments, not body edits)

Run summaries are linked by Run ID from Issue Comments; current PR and verified evidence are linked below. The Agent must not overwrite Goal/Scope/AC to manufacture completion.

- Draft PR: [link if any]
- Latest verified SHA: [commit if verified]
