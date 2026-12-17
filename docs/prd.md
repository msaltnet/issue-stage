# PRD — Parallel Agent Development Studio

**상태: 목표 요구사항 / 2026-12-16 · 설계 확정 방향, 구현 미착수**

## 1. 문제

한 명의 Director가 여러 프로젝트를 운영할 때 프로젝트별 지시 반복·맥락 전환·검증 누락·Agent 상태 관리가 병목이다. CI와 모델의 여유 용량이 있어도 승인된 작업을 배정하고 검증할 흐름이 없으면 진척을 이어가기 어렵다. 자율적으로 코드만 많이 수정해서는 '품질'이 높아졌다고 볼 수 없다.

## 2. 제품 한 문장

**한 사람이 목표를 설정하고, 여러 프로젝트에서 Agent가 동시에 개발·검증·개선하며, 완료 조건이 객관적으로 입증된 결과만 다음 날 검토하도록 제시하는 Issue-first AI 개발 운영 시스템.**

### 두 가지 주된 사용자 목표

| 모드 | Director의 입력 | 에이전트의 책임 | 제품 결과 |
| --- | --- | --- | --- |
| **Issue Mode** | 구체적인 Issue, 승인된 Scope·AC·예산 | 단계별 구현→독립 리뷰→UT/E2E/Docs 병렬 QA→증거 보고 | 검증된 PR과 정확한 SHA의 승인 대기 |
| **Mission Mode** | 크고 불완전한 제품·기능 목표, 제약·성과 기대 | 상세 PRD/TRD 설계→독립 설계 리뷰→하위 Issue 의존성 계획→승인 이후 장시간 연속 CI 수행→전체 통합 QA | 설계와 계획 + 실제 구현된 통합 후보 + 아침 결과 보고 |

두 모드 모두 **이슈/PR/CI/Docs를 운영 정본으로 사용**하고 매 Execution 시작마다 재평가한다. Mission은 별도의 실행 플랫폼이 아니라 **상위 Issue의 승인 계획을 따라 여러 Issue Mode를 실행**하는 기능이다. 설계 승인이 없으면 구현할 수 없다.

[상세 두 시나리오](use-cases.md) · [Mission Gate와 순차 실행](mission-mode.md) · [사용 가이드](getting-started.md)

## 3. 사용자의 일

- Director는 프로젝트 우선순위, 목표, 승인된 Issue Scope/AC, 예산을 정한다.
- Director는 아침에 완성된 증거, 차단된 항목, 예외와 위험만 검토한다.
- Director는 병합/배포와 위험 수용에 대해 버전별로 별도 결정을 내린다.

**사람이 하지 않아야 하는 일**: 매 Agent에게 현황을 반복 설명, 밤새 세션 수동 유지, Issue·PR·문서의 상태 중복 입력, 테스트 통과 여부를 수동 추정.

## 4. 주요 사용 시나리오

**UC-01 — 동시 3개 프로젝트**: 프로젝트 A/B/C의 승인된 Issue가 서로 다른 CI Job에서 **동시** 실행된다. 프로젝트 A가 실패해도 B/C는 진행 가능하다. 전체 모델·CI 한도를 초과하면 나머지는 큐에서 대기한다.

**UC-02 — 실행마다 다시 계획**: CI Run이 시작될 때 현재 Issue revision, PR HEAD, Checks/Review, 문서, 차단 의존성을 읽는다. PR에 실패한 테스트가 있으면 IMPLEMENT 대신 FIX/VERIFY를 선택할 수 있다.

**UC-03 — 반복 품질 개선**: 처음 수정한 코드가 lint/테스트는 통과해도 AC 검증과 독립 리뷰에서 문제가 드러나면 같은 Issue Scope 안에서 다음 실행으로 보완한다. 여러 번 실행했더라도 모든 게이트 통과 전에는 Done이 아니다.

**UC-04 — 야간 여유 자원**: 승인된 Night Plan에 있는 Issue를 모델과 CI의 가용 용량 내에서 실행한다. 주간 우선 서비스에 부하가 생기면 신규 Agent를 배정하지 않고, 진행 중 Run은 안전하게 중지한다.

**UC-05 — 아침 감독**: 전체 프로젝트 중 완료 조건을 충족해 Needs Review인 PR, 회귀/차단/승인 요청, 지난 밤 검증된 개선 내용과 실행 사용량을 한 화면/보고서에서 확인한다.

## 5. 핵심 기능 요구사항

| ID | 요구 | 완성 조건 |
| --- | --- | --- |
| FR-01 | Project allowlist 및 여러 Repo Issue 조회 | 허용 3개 이상 Repo의 후보를 구분하여 조회 |
| FR-02 | Issue 목표/Scope/AC/승인 revision 계약 | 승인되지 않은 Issue 또는 변경된 목표 실행 0 |
| FR-03 | 매 Execution 시작 시 재오케스트레이션 | 최신 Snapshot 기반 하나의 유효 다음 단계/대기 사유 결정 |
| FR-04 | Portfolio 우선순위·의존성·공정성 | 차단 Issue 배정 없음, 우선순위와 선택 근거 기록 |
| FR-05 | 병렬 CI 배정·동시성/충돌 통제 | 독립 3개 Project의 Job 중첩, 한 Issue 동시 쓰기 0 |
| FR-06 | OpenCode·Claude Code CLI 직접 실행 | 승인된 모델과 격리된 CI에서 CLI 호출. 관리형·자체 호스팅 환경에서 엔진별 호환성 검증 |
| FR-07 | 실행 결과 영속 기록 | 모든 Run의 결정/시작 버전/결과/근거가 Issue/PR/CI에 연결 |
| FR-08 | 완료 조건별 증거 매핑 | 필수 AC마다 PASS와 재현 가능한 증거가 존재 |
| FR-09 | 독립 검사·보안·회귀 및 SHA 검증 | 모든 필수 Gate 통과 없이는 Needs Review 금지 |
| FR-10 | 유한 개선 루프/중단·복구 | 실패/회귀/정체/예산 소진 시 기록·안전 중단 |
| FR-11 | 야간 Capacity Scheduler | 여유량 불명·부하 급증 시 신규 실행 제한 |
| FR-12 | Morning Brief / Review Queue | 프로젝트별 진척, 승인 대상, 실패·미검증 구분 |
| FR-13 | 실행·PR·Docs 승인 분리 | 무승인 병합/배포/요건 완화 0 |

### FR-14 — 독립 병렬 검증과 Fan-in

- Reviewed가 되면 **UT / E2E / Docs의 독립 검증을 동일 후보 PR HEAD SHA에서 병렬로 시작**한다.
- 개별 Subcheck는 PENDING/RUNNING/PASS/FAIL/BLOCKED/STALE를 갖고 CI 및 검증 증거를 기록한다.
- 세 검사 **전부 PASS**, 독립 Reviewer 통과, 현재 SHA 일치 및 다른 필수 Gate 통과 시에만 Verified 전이.
- 하나라도 누락/실패/환경 불가이면 차단·수정 후 재검증. SHA 변경 시 세 검사와 Reviewer 재실행.
- Verified를 마지막 인간 승인과 Merge 성공으로 Done으로 전이. UI에는 Stage와 검증 결과 3개를 독립 표시.

제품 최종 수락 검증: 서로 다른 프로젝트 3개가 병렬 진행되는 동안 각 Issue 내부에도 UT/E2E/Docs 독립 검증이 병렬 실행되어, **실행 완료 순서와 무관하게 마지막 PASS 이후에만 정확히 한 번 Verified**로 전이한다. 모든 필수 결과가 동일 SHA가 아니면 전이를 거부한다.

### FR-15~FR-19 — Mission Mode (Design-first long-running delivery)

| ID | Mission 요구사항 | 완료 기준 |
| --- | --- | --- |
| FR-15 | 상위 Mission Issue와 버전 고정 PRD/TRD/테스트·통합 전략 제안 | 설계 산출물과 독립 설계 리뷰·Director 승인 기록 |
| FR-16 | 승인된 계획을 Child Issue/AC/의존성 그래프로 분해 | 무승인 Child 실행 0; 선행 관계 및 실행 범위 명시 |
| FR-17 | 밤새 유한 CI Run을 연속 실행하고 매번 Mission과 Child 최신 상태 재평가 | 중단·재시작 후 Git 증거만으로 다음 작업 판정, 중복 실행 0 |
| FR-18 | 독립 Child 병렬, 선행 Child 순차 처리 및 미병합 통합 전략 | 승인된 격리 통합 참조 없이 미병합 코드 선행 사용 0 |
| FR-19 | 통합 후보 SHA의 Mission 전체 AC·UT/E2E/Docs·독립 리뷰, 아침 보고 | Child PASS만으로 완료 판정 0; 최종 SHA 증거와 인간 병합 승인 |

### 최종 제품 수락 기준 추가

- **Issue Mode 실증:** 한 승인 Issue의 실패→수정→독립 Reviewer→3가지 병렬 검사 통과→Verified 전이를 SHA와 CI 증거로 재현.
- **Mission Mode 실증:** 모호한 기능 목표에서 승인된 PRD/TRD, 최소 3개 Child Issue와 선행 관계, 2회 이상 중단·재개되는 야간 실행, 최종 **통합 SHA**에서 필수 Mission AC/UT/E2E/Docs PASS, 감독자 아침 보고 및 승인 대기 상태까지 재현.
- 상위 설계 승인 없이 구현 시작하거나 기존 AC/권한/범위를 자동 확대하는 건 **0건**.

## 6. 비기능 요구사항

- **보안** — Git 호스트·CI 러너·모델별 승인, 허용 목적지로의 통신, 최소 권한과 접근 감사, 프롬프트 주입 방어.
- **품질**: AC traceability 100% (필수 AC 기준), SHA 기반 Tests/Review, 증거 누락 시 fail-closed.
- **신뢰성**: Issue/PR 최신 버전 재조회, 중복 실행 억제, 불명확한 쓰기 결과에 대한 readback.
- **확장성**: 프로젝트 수와 동시 실행 슬롯 수 분리; 모델과 CI의 가용 용량에 맞춰 슬롯 조정.
- **단순성**: 별도 DB/Worker/Adapter 서비스·별도 대시보드는 필요가 검증되기 전 비목표.

## 7. 최종 수락 기준 (Release Gates)

**R1 — 동시성**: 최소 3개 서로 다른 프로젝트/Issue를 실제로 동시 실행해 테스트하고, 하나가 중지되어도 나머지가 독립 진행. 같은 Issue 중복 쓰기 0.

**R2 — 품질**: 후보마다 승인된 AC-ID 각각의 증거, 필수 자동 테스트·정적 분석, 회귀 검사, 독립 리뷰, 현재 PR HEAD 일치가 확인된 후에만 Needs Review가 됨. 증거 없는 완료 판정 0.

**R3 — 개선**: 초기 실패 후보 → 수정 → 전체 필수 검사 재실행 → 검증 통과/명시 중단의 이력과 SHA가 Issue·PR·CI에 남음. 실패를 감추거나 게이트를 삭제해 통과 처리하는 경우 0.

**R4 — 장시간 운영**: 야간 창, Capacity Gate, 예산/정체 중단, CI 재실행/오류 복구가 실제 샘플 환경에서 검증되고, 예상치 못한 실행 중복 0.

**R5 — 사람 중심**: 아침 Brief에서 프로젝트/Issue별 결과와 반드시 판단할 문제만 조회. 정확한 SHA의 PR 병합/배포는 사람의 별도 승인 전에는 불가.

**R6 — 데이터 경계**. 승인 범위를 벗어난 전송, 정보 유출과 정책 위반 0건.

## 8. 구현 경계

이 문서는 제품 목표다. 기존 SQLite 러너는 초기화 과정에서 제거했다. 현재는 로컬 스냅샷 판정, 모의 실행과 공개 샘플 실증까지 제공한다. 실제 에이전트 및 운영 연동은 계획 단계다. 구현 순서는 [Roadmap](roadmap.md), 구체 완료 판정은 [Quality Gates](quality-gates.md)에 따른다.
