# Roadmap — Issue-first Studio Rebuild

**2026-12-16 · 새 구현 기준 · 단계별 Done Gate (일정 보장 아님)**

## 배경

이전 SQLite/상주 Runner/Adapter 중심 구현을 제거했다. 새로운 기준은 **연결된 Git의 Issue·PR·Docs를 업무와 결과의 정본으로**, CI Runner에서 OpenCode/Claude Code를 직접 실행하는 설계다. 모든 Execution은 현 상태를 다시 읽고 다음 한 단계를 결정한다.

**최종 제품 목표**: 서로 다른 **3개 이상 프로젝트의 승인 Issue를 동시에**, 승인된 모델과 CI의 여유 용량으로 안전하게 진행하고, **사전 Acceptance Criteria + 필수 자동 검사 + 독립 리뷰 + 동일 SHA**를 충족해야만 사람에게 완료 검토를 요청하는 것.

## 두 사용 시나리오의 전달 계획

- **Issue Mode:** M1~M6에서 승인된 개별 Issue → CI Agent → 리뷰 → UT/E2E/Docs Fan-in → PR/아침 보고를 완성.
- **Mission Mode:** M7~M9에서 승인된 Mission Issue, 에이전트가 만드는 하위 Issue의 연속 실행, 최종 통합 품질 게이트를 추가. 별도 서버/Task DB 없이 기존 GHES 러너를 재사용한다.

[시나리오](use-cases.md) · [Mission 실행 계약](mission-mode.md) · [사용 방법](getting-started.md)

## 단계별 구현

| Milestone | 구현 범위 | 반드시 통과할 Done Gate |
| --- | --- | --- |
| **M0 — Clean Reset** | 기존 Runner/Adapter/SQLite/종속 테스트 제거. 새 ADR, 아키텍처, AC 품질 기준, Issue/PR/Run 템플릿 | 저장소에 오래된 Runner 코드/지침 없음; 새 요구사항·품질/동시성 계약 일치 |
| **M1 — Portfolio Orchestration Dry Run** | 가상 다중 Repo Issue/PR/CI/Docs Snapshot 수집 → 우선순위·정책 판정 → 병렬 후보와 Run Plan JSON 생성 | 3개 Repo fixture에서 승인/의존성/중복/HEAD/Capacity/충돌 Gate 테스트; 외부 쓰기 0 |
| **M2 — Issue → CI → Draft PR** | 승인된 Git 호스트·CI 연동, 격리 OpenCode 실행 (Claude Code는 호환성 검증 후), Issue Run Summary, PR/CI 링크 | 승인 Issue 1건을 실제 수정·테스트해 Draft PR과 정확한 SHA·Run ID·결과 기록 |
| **M3 — Strict Quality Loop** | AC별 증거, 고정 CI/테스트, 독립 Reviewer, 회귀/게이트 조작 차단, 반복 개선/중단 | 실패→재작업→최종 SHA의 모든 필수 Gate PASS; 실패/미검증은 Needs Review 진입 0 |
| **M4 — Concurrent Multi-project** | 중앙 Dispatcher, 전역/Repo/Issue 동시성·Model quota, 격리 Job, 실패 복구 | 서로 다른 3개 Repo에서 실제 **동시** 개발/검증; 한 Issue 중복 Writer 0, 한 프로젝트 실패 시 다른 작업 진행 |
| **M5 — Autonomous Night Shift** | 예약 실행, 모델·CI 가용 용량 확인, 우선 서비스 보호, 안전한 중지·재개 | 야간 승인 Task 실행, 부하 상승 시 신규 실행 차단, 오전 Run Summary 확인 |
| **M6 — Director Review UX** | Issue/PR/CI 기반 Morning Brief, 승인 대기·Blocked·품질 개선 비교 | Director가 여러 프로젝트의 검증 진척과 정확한 SHA 승인 대상만 빠르게 확인 |
| **M7 — Mission Design Gate** | 구체화된 Mission Issue와 승인자의 `human:ready`·`human:mission`, 본문이 바뀌면 재승인 | 미승인 Mission에서 하위 Issue 생성과 코드 실행 0 |
| **M8 — Mission Long Night Loop** | Mission 브랜치의 현재 코드를 보고 다음 하위 Issue 생성, 하위마다 Issue Mode 진행, 중지·재개 | 러너를 여러 번 종료/재시작해도 GitHub만으로 진척 재구성, 하위 Issue 중복 생성 0; Mission Scope·`max_children` 밖의 새 Task 0 |
| **M9 — Mission Integration Verification** | 최종 통합 SHA의 Mission AC, UT/E2E/Docs Fan-in, 분리된 에이전트의 통합 리뷰, 사람의 최종 승인과 병합 | Child PASS만으로 Mission Done 0; 통합 SHA 전체 게이트 PASS만 Verified |

### 병렬 검증 게이트 — 반드시 구현 및 검증

M3의 엄격한 Quality Loop는 **독립 Reviewer의 Reviewed → UT/E2E/Docs 병렬 검증 → Fan-in Verified → 사람 승인·Merge Done** 구조를 갖는다. [Verification Fan-out](verification-fanout.md)을 따른다.

기술 수락 기준: 세 검증이 서로 다른 순서로 완료되어도 같은 SHA의 PASS/PASS/PASS에서만 Verified, PENDING/FAIL/BLOCKED/STALE/SKIPPED가 하나라도 있으면 Verified 금지. DOC-only 변경 포함 HEAD 이동 시 Reviewer와 전체 검증 재실행. M4 다중 프로젝트에서는 **프로젝트 간 병렬 + 각 Issue 내 검증 Fan-out**이 동시에 가능해야 한다.

## 마일스톤별 독립 검증

### M1 — 실제 모델 호출 없이 먼저 결정 검증

- [x] 허용 Repo만 조회하는 Snapshot Reader (비민감 Fixture 우선).
- [x] 사람의 승인 Issue revision/AC/Scope/예산 유효성 검사.
- [x] PR HEAD와 최신 CI 상태/의존성 검증.
- [x] Priority·Project quota·충돌·LLM Capacity 기반 **최대 N개 병렬 후보** 선택.
- [x] 같은 Issue가 두 번 선택되지 않으며 실패 시 WAIT/NEEDS_INPUT/STOP 이유 반환.
- [x] Decision JSON과 tests; 결과를 읽기 전용으로 출력. **DB, 자체 Worker, 별도 Adapter 서비스 불필요**.

### M2~M3 — 실제 개발과 엄격한 완료 판정

- [ ] 승인한 샘플 저장소에만 접근하는 격리 CI.
- [ ] OpenCode/Claude Code CLI(호환성 검증) 직접 호출, Job timeout 및 정책 강제.
- [ ] Issue revision/현재 PR HEAD를 각 Run 시작/종료 전 readback.
- [ ] Run 결과를 Issue에, 변경/검증 근거를 PR/CI에, 지속 지식을 Docs PR로 기록.
- [ ] AC-ID ↔ Test/Check/Review ↔ SHA 연결, 필수 Gate 누락 시 자동 완료 거부.
- [ ] 회귀/정체/시간/토큰 예산 초과에 따른 중단. 병합·배포 자동화 금지.

### M4~M6 — 병렬 운영·밤·감독

- [ ] 3개 이상 프로젝트 병렬 작업의 실제 overlap과 모델·CI 할당량 준수 측정.
- [ ] CI Run 재시작/중복 Issue 선택/원격 쓰기 결과 불확실성 시 안전한 readback.
- [ ] 중요 서비스 부하 시 Dispatch 유보, 프로젝트별 fairness/priority 확인.
- [ ] 아침 보고서에 실제 증거 링크·미검증 항목·사람 판단 요청 표시.

## PR 단위 개발 방식

각 Milestone은 작고 독립적인 PR/Issue로 나눈다. 변경 PR 본문에 다음을 반드시 남긴다.

1. 목표와 승인된 Scope, AC-ID
2. 변경 경로와 검증 실행 방법
3. 실제 테스트 통과/실패, 실행하지 않은 검증
4. 보안/자원/동시성 영향과 회귀 위험
5. 미구현·후속 결정

## 현재 구현과 남은 범위

[M2 파일럿](m2-pilot.md)에 이어 [M3 판정기와 PR 검증](m3.md)을 제공한다. 승인 원본과 실제 리뷰·검사 수집, 중복 방지 원격 전이, 운영 환경의 자원 계측은 아직 남아 있다.

[M4 파일럿](m4.md)은 단일 표준 러너에서 임시 Git 저장소 세 개로 동시성과 실패 격리를 검증한다. 공유 디렉터리에서 독립 프로세스의 작성자·모델·검증 슬롯 한도를 검사한다. 단일 러너에서 배치별 경과 시간, CPU 시간과 프로세스별 최대 상주 메모리를 기록한다. 별도 표준 러너 세 대에 가상 프로젝트를 하나씩 배정하고 결과를 취합하는 실험도 제공한다. 호스트 간 전역 잠금과 실제 작성자 동시성 및 운영 할당량 검증은 후속 범위다.

[Issue Mode MVP](issue-mode-mvp.md)에서 M5의 한정된 실행 시간대와 부하 조건, M6의 가상 후보별 독립 증거 및 실제 Issue Stage PR의 읽기 전용 목록을 검증한다. 운영 환경의 M4~M6 완료 판정은 별개다.

**M7~M9는 [GHES 러너](ghes-runner.md)의 Mission Issue로 구현했고, 가상 GitHub와 실제 Git으로만 검증했다.** 실제 GHES와 모델에서의 확인이 남아 있어 마일스톤 완료로 판정하지 않는다. 설계 PR 작성, 아침 보고 자동 작성, 토큰 예산은 구현하지 않았다. 대화로 Issue를 작성하는 [스킬](getting-started.md#5-issue-작성-스킬-사용하기)도 추가했으며, 실제 GHES에 Issue를 등록하는 확인은 남아 있다.
