# Architecture — Concurrent Project Orchestration

**Status: target architecture · 2026-12-16**. 공개 샘플에서 고정 변경과 CI 검사를 확인했다. 실제 에이전트와 운영 환경 연동은 계획 단계다.

## 1. 한 사람, 여러 프로젝트, 병렬 실행

~~~mermaid
flowchart TB
    H[Human Director] --> ISS[Project Git Issues + Approved AC]
    P[Repo Docs + AGENTS.md] --> ORCH[Central Portfolio Orchestrator]
    ISS --> ORCH
    PR[Draft PRs + CI Checks + Reviews] --> ORCH
    CAP[Model / CI Capacity] --> ORCH
    TRIG[Schedule / Manual / Approved Issue Event] --> ORCH
    ORCH --> SEL[Policy / Priority / Dependency / Concurrency Gate]
    SEL --> J1[CI Run: Project A Issue]
    SEL --> J2[CI Run: Project B Issue]
    SEL --> J3[CI Run: Project C Issue]
    J1 --> A1[OpenCode or Claude Code]
    J2 --> A2[OpenCode or Claude Code]
    J3 --> A3[OpenCode or Claude Code]
    A1 --> V1[Fixed CI + Independent Review]
    A2 --> V2[Fixed CI + Independent Review]
    A3 --> V3[Fixed CI + Independent Review]
    V1 --> OUT[Issue Run Summaries + PRs + Docs PRs]
    V2 --> OUT
    V3 --> OUT
    OUT --> ORCH
    OUT --> MORNING[Morning Brief / Human Review]
    MORNING --> H
~~~

위 세 Job은 **서로 독립적 Issue이고 자원/정책을 통과한 경우에만 동시 실행**된다. 그림의 병렬성은 아키텍처 목표이며 실제 성공 결과가 아니다.

## 2. 역할과 책임

| 역할 | 책임 | 권한 경계 |
| --- | --- | --- |
| Director (Human) | 프로젝트 목표, Issue AC, 우선순위·예산, 승인, 완료 판정 | 정확한 버전 승인 |
| Central Dispatcher (small CI script) | 다중 Repo Issue 수집, 순위/자원/의존성 게이트, 작업 배정 | 허용 목록과 실행 승인 내 |
| Per-run Orchestrator (small CI script) | 실행 직전 최신 Snapshot 수집, 다음 단계 결정, Run Plan 고정 | 정책 검사 이후만 CLI 시작 |
| Coding Agent (OpenCode/Claude Code CLI) | 한 Task 범위의 코드 수정·테스트 요청 | 별도 CI 격리·최소 권한 |
| Deterministic Verifier | 명세된 빌드/테스트/정적 분석과 SHA 비교 | 변경 금지된 Gate 계약 |
| Independent Reviewer | 설계·보안·회귀·유지보수성·AC 검토 | 별도 읽기 세션; 자기 PR 승인 불가 |
| Reporter (small CI script) | Issue Run Summary, PR Checks/Body, 장기 Docs PR | 중복 쓰기 검증 및 비밀 마스킹 |

## 3. 정본과 기록 장소

- **Issue**: Goal, 허용 Scope, AC-ID, 의존성, 최대 시도/야간 실행/사람의 승인과 요건 revision digest.
- **PR/Branch**: 구현 변경, 실제 HEAD SHA, 관련 Issue, 리뷰, 테스트/체크, 위험과 남은 일.
- **CI**: 각 Run의 결과와 현재 SHA에 묶인 테스트/리뷰 증거. 상세 로그는 보존 기간과 접근 통제.
- **Docs**: 장기간 재사용할 아키텍처 결정, API 계약, 운영 절차, 검증 기준. Run별 로그를 쌓는 장소가 아니다.
- **No second Task Ledger**: 실행 대기/수행/중단 상태는 Git/CI 증거에서 재구성. 불가피한 조정 토큰은 임시 기술 상태일 뿐 목표의 정본이 아니다.

## 4. Three-level orchestration: Portfolio / Mission / Issue

**Mission decision (미션별 계획 상태):** 상위 Mission Issue와 승인된 Design PR/Plan revision, 하위 Issue 의존성·결과·통합 전략·남은 예산을 읽는다. 설계가 승인되지 않았다면 PRD/TRD·검토 단계만 후보로 제안한다. 승인 후에는 의존성·용량·보안 조건을 충족하는 Child Issue를 실행 가능 집합에 넣는다. 기존 Child가 Verified라도 미병합이면 **승인된 격리 통합 참조(Integration branch 또는 Stacked Draft PR)** 를 기준으로만 후속 작업한다. 통합된 최종 SHA는 별도로 Mission 전체 UT/E2E/Docs 검증한다.

**Portfolio decision (매 Dispatch)**: 승인 Issue + 열린 PR + 차단된 의존성 + 모델 가용성 + 동시성 제한을 모아 서로 충돌하지 않는 실행 후보를 선택한다. 높은 우선순위, 완료 임박 검증, 공정성/노후도를 고려하고 한 프로젝트 독점을 막는다.

**Issue decision (매 Run 직전)**: 현재 Issue 승인 revision 및 Docs와 PR HEAD, CI/Reviewer 결과를 읽고 **IMPLEMENT / FIX / VERIFY / REVIEW / REPORT / WAIT / NEEDS_INPUT / NEEDS_REVIEW / STOP** 중 한 가지를 고른다.

다음 Run은 이전 Run의 제안을 그대로 실행하지 않고 다시 **최신 상태**에서 판단한다. 오래된 스냅샷/이동된 HEAD/요건 변경/취소된 승인은 fail-closed.

**Mission의 장기 상태는 별도 DB가 아니라 상위 Git Issue + 버전 고정 Docs + 하위 Issue/PR/CI의 증거로 재구성**한다. 각 유한 Run 시작 시 세 수준을 다시 조회한다. Mission 변경/범위 변경은 인간의 설계 재승인을 요구한다.

[Mission 계약](mission-mode.md) · [두 사용 시나리오](use-cases.md)

## 5. 병렬성 및 점유

- **Global max active jobs**, **model max inflight**, **project quota**, **per-repo write limit**, **per-Issue max 1 writer**, **resource capacity floor**를 모두 만족해야 실행 가능.
- 동일 Repo의 다른 Issue라도 동일 파일/컴포넌트 변경을 예상하면 병렬 쓰기를 피하거나 충돌 검증/직렬 통합 순서를 명시한다.
- 중앙 Dispatcher는 직렬 평가·배정하지만, **선정된 Job 자체는 병렬** 실행한다.
- 각 실행은 별도 Checkout/Worktree/Job 격리. PR 생성·상태 쓰기 전 기대 HEAD를 readback한다.
- 다른 프로젝트의 단위 작업이 실패해도 독립 Task는 계속 진행. 단 보안 문제나 전체 Kill Switch는 중앙 중단.
- CI의 Repository 범위 Concurrency Group만으로 **저장소 간 잠금이 성립한다고 가정하지 않는다**. 배정/실행 지점에서 중복 방지 계약을 별도 검증한다.

## 6. Stage Machine & Parallel Verification

~~~mermaid
flowchart TD
  A[Idea] --> B[Ready]
  B --> C[Implemented]
  C --> D[Reviewed]
  D --> P[Parallel verification jobs]
  P --> U[UT]
  P --> E[E2E]
  P --> DOC[Docs]
  U --> J{3 PASS + same SHA + review valid?}
  E --> J
  DOC --> J
  J -->|Yes| V[Verified]
  J -->|Fail or Stale| C
  V --> H[Human approval + Merge]
  H --> DONE[Done]
~~~

**Issue Stage는 단일 값, UT/E2E/Doc 검증은 각각 병렬 Subcheck**로 분리한다. 개별 검증 Agent는 결과 및 근거만 게시하며, 최종 Verified 전이는 중앙 CI Policy의 모든 검증 결과를 합치는 Fan-in이 수행한다. 각 결과는 PR HEAD SHA, 승인 Issue revision, CI Run/Evidence에 고정한다.

수정 Commit이 생기면 Reviewer와 세 검증 결과를 모두 STALE로 처리하고 재실행한다. Blocked는 원래 Stage를 기억하는 예외/실행 상태로 모델링한다.

[Verification Fan-out/Fan-in](verification-fanout.md)

## 6. Done Gate와 개선 루프

Task가 완료 조건을 달성했는지 여부는 **사전 AC → 실제 테스트/검토 증거 → 동일 후보 SHA → 사람 완료 승인**으로 평가한다. 상세 규약은 [Quality Gates](quality-gates.md)를 따른다.

코드 구현은 반복될 수 있지만 검증 조건 완화, 자체 리뷰만으로 승인, 무한 재시도는 금지된다. 매 Cycle은 유한하며 FAIL/REGRESSION/STAGNATION/BUDGET_EXHAUSTED 상태를 기록한다.

## 7. Night Shift와 실행 환경

Night Shift는 중앙 CI의 **시간 창 + 용량 Gate**를 통해 여유 모델·CI 용량을 활용한다. 우선 업무가 증가하면 신규 Run을 멈추고 현재 Run은 안전한 경계에서 종료/체크포인트로 전환한다. 실환경 모델/망/라이선스는 별도 검증이 필요하다.

공개 여부와 호스팅 방식은 독립적으로 선택한다. Git 호스트, CI 러너, 모델 제공자 각각에 허용 데이터와 권한을 지정하고 비공개 데이터는 승인된 경계에서 처리한다. 모델 전환은 허용 목록과 정책을 따른다.
