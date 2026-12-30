# Quality Gates — Strict Definition of Done

**상태: 제품 완료 계약 / 2026-12-16**

## 핵심 원칙

**완료 조건은 실행 전에 사람이 명확히 정의한다. 검증은 후보 SHA 기준으로 수행한다. Agent 자기 판단, 반복 횟수, PR 생성, CI 일부 통과만으로 완료가 아니다.**

각 Issue에는 AC-1, AC-2... 형태의 검증 가능한 Acceptance Criteria를 두고, 각각 **어떤 테스트/검사/증거로 입증할지**를 미리 정의한다. 모든 필수 AC가 PASS라는 근거가 있어야 한다. 필요 시 UI·디자인 항목은 이미지/기기 테스트 등 적절한 증거와 사람 확인을 필수화한다.

## Reviewed → Verified: 병렬로 3개 필수 검증

기존의 Reviewed는 독립 코드 리뷰가 통과한 상태이고, **Verified는 UT·E2E·Docs 세 필수 검증 결과를 결합한 Fan-in 결과**다. UT/E2E/Doc Verified는 순차적인 Stage가 아니라 독립적 병렬 상태다.

| 필수 Subcheck | 판정 주체 | PASS의 최소 근거 |
| --- | --- | --- |
| **UT Verified** | 독립 UT CI/Verifier | 승인된 Unit/Contract Test, 정적 검사, 후보 SHA 및 CI Check 기록 |
| **E2E Verified** | 독립 E2E CI/Verifier | 승인된 사용자 핵심 시나리오의 실행·결과·환경·후보 SHA |
| **Doc Verified** | 독립 Docs CI/Verifier | 사용자/개발 문서·예제·링크·인터페이스의 구현 일치성, 후보 SHA. 문서 변경 불필요 판단도 **명시적으로 검증 후 PASS** |

**Verified = UT PASS ∧ E2E PASS ∧ Docs PASS ∧ 현재 PR SHA 일치 ∧ Reviewer 및 나머지 필수 CI PASS.** SKIPPED/UNKNOWN/BLOCKED/PENDING/STALE은 PASS가 아니다. QA 환경이 준비되지 않으면 Blocked 상태를 기록하고 Director 판단을 요청한다.

검증 중 새 Commit으로 SHA가 바뀌면 **3개 Subcheck와 Reviewer 모두 무효화 후 재실행**한다(MVP 보수 정책). 실패해서 수정을 시작하면 Implemented로 되돌아가 새 SHA에 대해 독립 리뷰부터 다시 수행한다. 작업 중 상태 표시와 완료 Stage를 섞지 않는다.

**Stage 계약:** Idea → Ready → Implemented → Reviewed → Verified → Done. Blocked는 모든 Stage에 걸친 별도 상태/차단 이유이며 원래 Stage를 유지한다.

세부 상태 머신, 원자적 Fan-in 조건과 회귀 테스트는 [Verification Fan-out](verification-fanout.md)이 정본이다.

## Mission Mode 추가 Gate — 통합 제품 검수

**Issue Mode의 Verified는 개별 Issue 후보에 대한 검증이고, Mission Mode의 Verified는 전체 통합 후보에 대한 검증이다.** 개별 Child Issue의 검증 완료만으로 Mission의 제품 목표 달성을 주장할 수 없다.

설계 승인의 대상은 **Mission Issue 자체**다. 등록된 승인자가 목표·Scope·완료 조건·제외 범위·설계 결정을 확인하고 `human:ready`와 `human:mission`을 붙여야 하위 작업을 시작할 수 있다. **Mission Scope·`max_children` 밖**의 새 Child Issue나 Scope 증대는 구현 전에 다시 승인받는다. 본문을 고친 경우에도 새 승인이 필요하다.

최종 Mission 게이트는 다음을 모두 확인한다.

1. 현재 Mission Issue 본문이 승인된 상태이고, 열린 Child Issue가 없으며, 통합 브랜치가 최신 기준 브랜치를 포함한다.
2. 최종 통합 후보의 **동일 Commit SHA**에서 Mission의 제품 수준 AC 각각에 실제 테스트/증거가 연결된다.
3. 통합된 제품의 **UT PASS, E2E PASS, Doc PASS**와 **독립 통합 리뷰 PASS**, 필수 CI 및 보안/회귀 Checks PASS가 같은 SHA에 유효하다.
4. 기준 브랜치로의 실제 병합은 **해당 버전을 승인한 사람의 별도 결정** 후에만 수행하며, 병합되기 전 Mission은 Done이 아니다.
5. 새 Commit으로 통합 SHA가 달라지면 이전 최종 통합 QA를 PASS로 재사용하지 않는다.

**Mission Verified ≠ Child Issues Verified 전체 합계.** 러너는 통합 SHA의 UT·E2E·Docs와 에이전트 리뷰, 변경 범위를 확인한다. 완료 조건별 증거와 저장소의 필수 CI는 리뷰어와 병합 담당자가 PR에서 확인한다. 통합을 진행할 수 없으면 `agent:blocked`와 이유를 남긴다.

[Mission Mode](mission-mode.md) · [두 사용 시나리오](use-cases.md)

## 게이트 순서

| Gate | 필수 확인 사항 | 불충족 시 |
| --- | --- | --- |
| **G0: Authorization** | 승인 Issue revision, Scope/allowed paths, 예산/시간, 현재 Repo/PR HEAD | WAIT / 재승인 요청 |
| **G1: Acceptance Traceability** | 각 필수 AC-ID ↔ 고정된 테스트/검토 방법 ↔ 결과/증거 링크 1:1 매핑 | Needs Input/수정 |
| **G2: Automated Quality** | 빌드, lint/typecheck, 관련 unit/integration 테스트, repo의 필수 CI Checks | 실패/재작업 |
| **G3: No Regression & No Gaming** | 고정 Baseline 대비 오류/성능·호환성 퇴행 없음; 테스트/검사 삭제·약화·우회 없음 | 차단/사람 승인 |
| **G4: Independent Review** | 구현 세션과 분리된 Reviewer의 설계/보안/유지보수·AC 충족 검토, 미해결 필수 지적 0. Reviewer는 사람이거나 구현과 분리된 읽기 전용 에이전트 실행 | 재작업 |
| **G5: Artifact Integrity** | 테스트/리뷰/AC 증거가 **모두 현재 후보 Commit SHA**를 참조하고 승인 Scope 내 변경 | stale → 재검증 |
| **G6: Audit & Reporting** | Run ID, 결정, Issue revision, PR/SHA, 근거와 잔여 위험이 Issue Run Summary/PR에 기록 | 보고 보완 |
| **G7: Human Decision** | 해당 정확한 버전에 대한 Director 완료 승인 또는 [위임된 병합](#위임된-병합). 배포는 항상 별도 인간 결정 | Needs Review 유지 |

**G0~G6 모두 PASS여야 Needs Review.** G7은 최종 Done/병합과 같은 인간 결정. CI가 실행되지 않았거나 SKIPPED/UNKNOWN/STALE이면 PASS 취급하지 않는다.

## 위임된 병합

운영자가 프로젝트에 `auto_merge`를 허용한 GHES 러너는 다음을 **모두** 확인한 경우에만 사람의 별도 결정 없이 병합한다.

1. 등록된 승인자가 붙인 라벨에 근거한 계획 승인이 현재 본문에 유효하고 중지 요청이 없다.
2. 분리된 에이전트 리뷰가 **현재 SHA**를 통과시키고 사람의 리뷰가 필요 없다고 판단했다.
3. 같은 SHA에서 UT·E2E·Docs와 저장소의 CI가 통과했다.
4. 변경이 승인된 파일 안에 있고, PR이 최신 기준 브랜치를 포함하며, 선행 Issue가 모두 끝났다.
5. 사람의 변경 요청이 남아 있지 않고, 지정된 리뷰어가 이미 관여한 PR이 아니다.

하나라도 확인할 수 없으면 사람에게 넘긴다. 커밋이 바뀌면 처음부터 다시 확인한다. 구현과 리뷰를 모두 에이전트가 하므로 고정된 검사와 필수 CI가 부족한 저장소에는 허용하지 않는다. Mission의 최종 통합과 배포는 위임 대상이 아니다.

## AC 평가 기록

~~~yaml
issue: sample-org/project-a#125
approved_revision: example-issue-digest
candidate_sha: example-commit-sha
acceptance:
  AC-1:
    text: "기존 API 응답 호환성 유지"
    required: true
    method: "contract tests"
    status: PASS
    evidence: "CI run / check ID (same SHA)"
  AC-2:
    text: "새 실패 케이스 재현 테스트 추가 및 통과"
    required: true
    method: "regression test"
    status: PASS
    evidence: "CI artifact / test name / same SHA"
  AC-3:
    text: "개인정보/보안 정책 위반 없음"
    required: true
    method: "policy scan and independent review"
    status: PENDING
    evidence: null
gate_result: NOT_READY
~~~

위 값은 **실행 증거가 아닌 형식 예시**다. AC-3이 미완성이므로 NOT_READY이며 PR 생성 여부와 상관없이 완료되지 않는다.

## 무엇으로 품질 향상을 측정할까?

- 버그 수정: 고정 재현 테스트가 이전 FAIL → 후보 PASS이고 기존 필수 테스트도 PASS.
- 기능 개발: AC별 기능 동작 테스트 및 수용 테스트, 예외/오류 케이스와 호환성 검증.
- 리팩터링: 기존 행동/계약 일치 + 정적 분석/복잡도/유지보수 근거. 변경 LOC 자체는 성과 아님.
- 성능: 동일 데이터·환경의 비교 가능한 p50/p95/리소스 실측치, 정확성 회귀 없음.
- UI: 화면/접근성/기기 조건의 지정 검증, 자동화가 불가능한 필수 항목은 사람의 명시 승인 필요.
- 문서/조사: 기술적 사실에 대한 출처/재현, 예제 빌드/링크 검증, 명세 충돌 검사.

**커버리지 목표는 보조 지표일 뿐이다.** 테스트를 삭제하거나 AC/성능·Lint 기준을 완화해 수치를 좋게 만드는 변경은 통과로 인정하지 않는다. 기준 변경이 필요하면 Issue 수정 → 인간 승인 → 새 Baseline 기록.

## 반복 개선/실패 중단

한 Task의 Implementation과 Verification은 독립된 **유한 Cycle**로 진행한다. 매 Cycle마다 현재 SHA를 재검증한다.

- 실패를 찾아 **승인 범위 안에서 수정 가능한 경우에만** 다음 Cycle.
- 같은 실패/품질 개선 없음이 지정된 연속 횟수에 도달하면 **STAGNATED** 중단.
- 기존 통과 검사에 회귀, 수정 범위 초과, 위변조/정보유출/보안위반이면 즉시 **BLOCKED**.
- Token/시간/실행 시도 예산 또는 야간 창 종료 시 **PAUSED/BUDGET_EXHAUSTED**. 기존 검증 후보는 보존.
- Requirements/기준/PR HEAD 변경 시 새로운 Snapshot에서 재평가; 기존 PASS 증거를 새 SHA에 재사용하지 않음.

**최종 Candidate는 모든 필수 검증이 동일 SHA에서 완료된 마지막 검증 후보**다. 미검증 실험 Commit이 더 최신이라면 Needs Review로 보낼 수 없다.

## 품질 계약 변경 방지

- Agent가 Gate 테스트 스크립트, CI Workflow, 보안 설정, AC 자체를 수정하면 **승인된 Scope/정책**에 해당하는지 독립 검사한다.
- 필수 검사 disable, test skip, 예외 묵살, Baseline 변경, 결과 스푸핑은 차단.
- 코드와 테스트/검증 정책을 동일 Agent가 임의로 바꾸고 승인하는 구조 금지.
- Reviewer는 실행 세션과 독립된 읽기 세션이며 직접 병합할 권한이 없다. 위임된 병합은 러너가 조건을 확인한 뒤 수행한다.
- 불확실·평가 불가 항목은 ASSUMED PASS가 아니라 **NEEDS_INPUT**.

## 최종 Gate 증명

정확한 Issue revision, 현재 PR SHA, AC별 증거, 필수 CI checks, Reviewer의 독립 검토, 해결되지 않은 위험, 자원/작업 이력을 PR에 보여준다. **사람이 그 버전을 확인하거나 위임된 병합 조건을 충족한 후 Done을 결정**한다. 실제 병합·배포는 별도 권한·환경·버전 승인 대상이다.
