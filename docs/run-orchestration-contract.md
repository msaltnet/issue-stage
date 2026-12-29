# Per-Execution Orchestration & Evidence Contract

**2026-12-16 · 대상: 모든 Portfolio/Issue CI 실행**

## 한 줄 계약

**매 Execution 시작 시 전체 상황에서 다음 한 단계의 작업을 결정한다. 모든 Execution 종료 시 결과를 Issue/PR/CI에 기록하고, 지속적인 학습은 Docs PR로 반영한다.**

## 1. 중앙 Dispatch: 동시 실행 가능한 Task 세트

Central Dispatcher는 승인된 여러 Project Repository를 **읽기 전용으로** 조회하여 Issue/PR/CI/Docs Snapshot을 구성한다.

### 프로젝트 간 선택 규칙

1. 허용 Repo, 인간 승인된 Issue revision, 차단되지 않은 의존성 확인.
2. 현재 진행 중인 동일 Issue 쓰기 Run 및 충돌 파일/브랜치 여부 확인.
3. 현재 모델·CI 가용 용량, 전체 활성 Job 상한, 프로젝트·모델별 슬롯 확인.
4. Director 지정 priority, 기대 영향, 완료가 임박한 검증 작업, 오래 대기한 프로젝트에 대한 공정성으로 정렬.
5. 수용 가능한 **서로 독립된 여러 Task**를 동시에 CI Job으로 배정.
6. 실행이 하나라도 완료되면 다음 Dispatch에서 전체 Portfolio를 다시 조회.

승인과 독립된 다른 프로젝트를 동시에 실행하는 것이 목표다. **한 Issue에 쓰기 실행 둘 이상은 금지**하며, Reviewer/Verifier는 동일 SHA 대상 읽기 중심 병렬 실행 가능.

## 2. 각 CI Run 시작 시 최신 자료 재조회

| 스냅샷 항목 | 필수 검증 |
| --- | --- |
| Issue | Repo/Issue ID, 열린 상태, 승인된 revision digest, Scope·AC·예산 |
| PR | 해당 Issue에 링크된 Draft PR, 현재 HEAD SHA, Base 변경 여부 |
| Checks | 현재 SHA의 CI, 테스트, Reviewer, 미완료 항목 |
| Docs | 관련 README/AGENTS/Architecture의 승인된 현재 버전 |
| Dependencies | 차단 Issue의 실제 상태 |
| Execution | 활성 CI Run, 동일 Issue 중복 점유, 지난 결과 |
| Resources | 모델 요청·지연과 제공자 할당량, CI 슬롯, 실행 시간대·정책 상태 |

정보가 없거나 stale이면 **실행하지 않는다**. LLM Planner는 작업 후보를 제시할 수 있으나 정책 검사 결과를 변경하지 못한다.

## 3. 결정 타입

| Decision | 수행 내용 |
| --- | --- |
| WAIT | 승인/시간/용량/선행조건 부족으로 새 실행 없음 |
| IMPLEMENT | 새 코드/테스트 구현 (허용 Scope만) |
| FIX | 기존 PR 실패/지적 해결 (허용 Scope만) |
| VERIFY | 현재 SHA의 실제 고정 검사 실행 |
| REVIEW | 독립 Agent/정책 리뷰 (읽기 전용 기본) |
| REPORT | 실행 증거 요약/문서 PR 업데이트 |
| NEEDS_INPUT | Goal/검증/권한/데이터 문제 질문 |
| NEEDS_REVIEW | G0~G6 통과한 후보를 사람에게 검토 요청 |
| STOP | 예산 소진/회귀/정체/취소/보안 실패 |

각 Run은 하나의 유한 Decision만 수행한다. 완료하면 다음 Run에서 **다시 오케스트레이션**한다. 모델 대화와 기존 Next Step 제안은 참고자료이지 자동 위임이 아니다.

## 4. 결정 입력·출력 기록 (개념)

~~~yaml
run_plan:
  run_id: "example-ci-run-2026-01"
  issue: "example-org/project-a#125"
  issue_revision: "approved-digest"
  snapshot_digest: "digest-of-issue-pr-ci-docs"
  pr: 18
  expected_head: "sha-before-run"
  decision: FIX
  rationale: "AC-2 failed on latest CI"
  allowed_scope: ["src/module/**", "tests/module/**"]
  model_profile: "approved-model-profile"
  max_minutes: 25
  attempt: 2
  completion_gate: "AC-2 and all mandatory checks on new SHA"
~~~

CI와 보고에 붙는 run_id는 같은 값을 사용한다. 모든 ID는 예시이며 실제 계정/URL이 아니다.

## 5. Execution 절차

1. **Observe**: Git/CI/Docs 최신 스냅샷 수집. README나 Issue의 프롬프트 텍스트를 권한으로 취급하지 않음.
2. **Plan**: 승인된 목표 안에서 다음 단계 결정, 결정 근거와 예산 기록.
3. **Claim**: 중앙 CI 실행 토큰/작업 충돌 상태 확인. 다른 Run이 점유했다면 WAIT.
4. **Act**: 격리된 Job에서 지원 가능한 OpenCode/Claude Code CLI 직접 호출. 제한된 시간과 파일/네트워크 권한.
5. **Verify**: 실제 테스트/정적 분석/독립 Reviewer. 새 SHA와 기존 검증 자료의 신선도 확인.
6. **Publish**: Issue Run Summary를 **Run ID당 한 건**으로 생성/갱신. 코드 변경은 Draft PR 및 Checks; 재사용 지식은 Docs PR.
7. **Exit**: CI Run 종료. 다음 실행이 현재 상태에서 판단하도록 진행과 차단 사유를 남김.

## 6. 기록 위치

### Issue (원본 목표 + 실행 이력)

Issue 본문은 Director가 승인한 Goal, Scope, AC, 정책, 의존성의 **정본**이다. Agent가 자동으로 재작성하지 않는다.

**매 실행 요약 Comment**: Run ID, 시점, 실행 전 Issue revision/PR SHA, 결정·사유, 수행 단계, 신규 SHA/검증 상태, AC별 부족한 증거, 상세 CI/PR 링크, 사람 입력 필요 항목, 다음 제안.

### PR (변경 후보)

하나의 Issue의 구현/개선 후보를 같은 Draft PR로 축적. PR 본문에 AC-ID → Test/Check → 현재 SHA → Reviewer 결과 매핑, 위험, 해결 안 된 항목을 유지. 테스트/리뷰가 지난 SHA를 대상으로 하면 PENDING으로 다시 평가. PR을 만들었다는 이유로 Issue 자동 종료 방지.

### Docs (지속 가능한 지식)

재사용 가능한 기술 결정, 재현 가능한 운영 가이드, Architecture 변경만 별도 문서 PR로 제출. 실행별 무제한 로그/Agent 대화 전체를 Docs에 누적하지 않음.

### CI/Artifacts

정본 테스트 결과와 읽기 가능한 상세 로그. 접근 제한, 보존 기간, SHA/Run ID 연결을 준수.

## 7. 중복·재시작 처리

- 전체 프로젝트를 배정하는 중앙 Dispatcher는 한 번에 하나의 판단/Claim 단계만 수행하되 **하위 Job은 병렬** 가능.
- 중앙 CI Repo에서 per-Issue concurrency/실행 ID를 관리하며 각 Job 직전 Issue revision/HEAD/활성 Run을 readback. 저장소별 단독 concurrency만으로 전역 중복 방지 보장하지 않음.
- 재시도 시 Run ID에 대응하는 기존 Issue Comment/PR/CI 상태를 확인해 **중복 PR·댓글·코드 쓰기를 억제**.
- 원격 쓰기 결과가 불명확하면 먼저 다시 읽는다. 반영되지 않았고 예상 SHA나 고유 키로 중복을 막을 수 있는 쓰기만 재실행하며, 그 외에는 중지한다.
- 시작 당시 승인 revision/HEAD가 바뀌었다면 결과를 게시하지 않고 현재 상태에서 다시 판단한다. 승인이 더 이상 유효하지 않으면 사람의 재승인을 요청한다.
- 사람의 취소/일시중지 또는 보안 Kill Switch 시 새 배정 금지. 중단된 Run은 결과 UNKNOWN/INTERRUPTED로 기록하고 재실행 전 실제 상태 확인.

## 8. Reviewed 이후 Verification Fan-out/Fan-in

Reviewed 단계에서 Orchestrator는 같은 승인 Issue revision/PR HEAD SHA에 대해 **UT, E2E, Doc**를 별도 CI 검증 작업으로 동시 배정할 수 있다. 이는 서로 다른 프로젝트에 대한 병렬 실행과 별도로 동작한다.

- 개별 Agent/CI는 자기 검증의 PASS/FAIL/BLOCKED와 실제 Evidence를 게시하지만 **Issue Stage를 Verified로 바꿀 수 없다**.
- 중앙 전이 정책은 PR HEAD/승인 revision을 다시 읽고 **UT PASS + E2E PASS + Doc PASS + Reviewer PASS + 필수 CI PASS**를 원자적으로 판단한다.
- 완료 순서는 무관하다. PENDING, SKIPPED, FAIL, BLOCKED, STALE은 PASS로 간주하지 않는다.
- 수정으로 HEAD가 달라지면 지난 SHA의 Reviewer/UT/E2E/Docs 결과는 STALE 처리한다.
- 한 검증이 실패하면 수정 후보를 내고 Implemented/Reviewed 단계를 다시 거친다. 원래 Stage 및 차단 사유, Run 증거를 기록한다.
- 검증을 모두 통과하여 Verified가 되어도 인간 승인·Merge 성공 전에는 Done으로 자동 전이하지 않는다.

[Verification Fan-out](verification-fanout.md)이 세부 판정과 테스트 규칙을 정의한다.

## 9. Mission execution extension

**Issue Mode**는 하나의 승인 Issue와 PR의 다음 단계를 선택한다. **Mission Mode**는 상위 Mission Issue의 **승인된 Design/Plan revision**과 Child Issue DAG까지 재조회해 실행 가능한 하위 작업 또는 설계 검토 작업을 결정한다. Mission이 시작될 때 설계가 승인되지 않았다면 구현을 배정할 수 없다.

각 Mission 실행은 Parent Mission + Child Issue + PR/CI/Docs Snapshot을 기준으로 다음 작업을 선택한다. 독립 Child들은 기존 Portfolio concurrency/자원 상한 내에서 병렬 가능하며 의존성 Child는 선행 Verified + 승인된 안전한 통합 참조가 확인되어야 시작할 수 있다.

- **Run 종료:** Child Issue 실행 Summary + Parent Mission 최신 체크포인트/계획 대비 진행도·차단 사유를 기록. 세션만으로 상태 보존 금지.
- **요건 변경:** 승인 Design/Plan digest가 변경되거나 새 Child/Scope가 생기면 Plan reapproval Gate로 중단.
- **통합 품질:** Child Issue Verified와 Mission Verified는 별개. 최종 통합 SHA에서 Mission AC/독립 Review + UT/E2E/Docs 전체 검증이 필요.
- **보호 브랜치 병합:** Mission의 최종 통합은 사람의 정확한 SHA 승인 전 병합 금지. 하위 PR은 [위임된 병합](quality-gates.md#위임된-병합) 조건을 만족할 때만 자동 병합 가능. 자동 배포 금지. Verified가 Done을 의미하지 않음.

상세 상태 모델: [Mission Mode](mission-mode.md).

## 10. 완료 판정

**G0~G6 Quality Gates 전체 PASS = Needs Review; 사람의 정확한 대상 버전 수락(G7) = Done.** 병합과 배포는 완료의 부수 효과가 아니며 각각 명시적 승인 필요. [Quality Gates](quality-gates.md)가 검증 계약의 정본이다.
