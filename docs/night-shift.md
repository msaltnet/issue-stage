# Night Shift — Multi-project Concurrent Scheduling

[Issue Mode MVP](issue-mode-mvp.md)는 가상 배치 한 번의 시간 예약, 외부 파일을 통한 부하 확인과 안전한 중지, 아침 보고를 제공한다. 아래는 운영 목표이며 실제 제공자 지표 연동과 Mission 실행은 남아 있다.

## 목표

Director가 낮에 선택한 **여러 프로젝트의 승인된 Issue**를 선택한 실행 시간대의 모델·CI 여유 용량으로 자동 병렬 처리하고, 매 실행마다 구현·검증·재개선 단계를 새로 판단한다. **야간 가동률이 아니라 검증된 품질과 일반 업무의 서비스 보호**가 목표다.

## 시간·자원 게이트

- **Night Window**: 시간대와 시작·종료 시각은 운영자가 정한다 (예: Asia/Seoul 22:00~07:00은 설명용).
- **Capacity**: 모델 사용 한도와 CI 슬롯을 확인한다. 관리형 환경에서는 요청 한도·대기열·지연을 확인한다. 자체 호스팅 환경에서는 제공되는 경우 GPU와 VRAM 지표도 사용한다.
- **Admission**: Metrics가 수집되지 않거나 불확실한 경우 fail-closed. 승인된 중요 업무의 우선 예약 용량을 남긴다.
- **Parallelism**: global max jobs, model max concurrent inference, per-project quota, per-repo write limit, per-Issue single writer.
- **Fairness**: 상위 우선순위를 존중하되 한 프로젝트에 자원이 독점되지 않도록 프로젝트별 점유 상한 및 대기시간 고려.
- **Preemption**: 우선 서비스 부하 급증 시 신규 Run을 막고, 이미 시작한 Job은 안전한 경계(검증/Commit/상태 기록)에서 협조적 취소.
- **Window close**: 시간 창 종료 시 새 Job 시작 금지, 진행 중 Job은 제한된 grace period와 명시된 종료 정책을 적용.

## Mission Mode의 장시간 순차 실행

기존 Issue Mode Night Shift 외에 **Mission Mode는 상위 Mission Issue의 승인된 설계·하위 의존성 그래프**를 입력으로 받는다. 한 번의 8시간 Agent 대화가 아니라 **유한 CI Run의 연속**이다.

1. 매 실행 시작 시 Parent Mission, 승인 PRD/TRD revision과 Child Issue/PR/CI, 전역 자원 지표를 새로 읽는다.
2. 설계 승인이 없거나 Child가 변경/추가되어 승인이 무효가 되었으면 **NEEDS_INPUT**으로 종료한다.
3. 선행 관계를 충족하는 Child들만 선택한다. 독립 Child는 병렬, 의존 Child는 순차. 미병합 선행 코드는 승인된 Mission integration 전략이 없으면 사용 금지.
4. 단일 Child의 한 단계 구현/리뷰/UT/E2E/Docs 검증 후 Issue와 Parent Mission에 새 체크포인트(승인 버전, 후보 SHA, 결과, 다음 후보)를 기록한다.
5. 새 Run은 이전 Agent 세션에 의존하지 않고 정본을 재조회한다. 시간 창·자원·시도 예산이 끝나면 중단하고 다음 날/다음 야간으로 이관한다.
6. 모든 Child가 Verified여도 Mission 자체는 통합 후보 SHA의 전체 AC/UT/E2E/Docs/독립 리뷰가 PASS가 될 때까지 완료가 아니다.

최종 보고는 [Mission Report Template](../templates/mission-report.md)과 [Mission Mode Contract](mission-mode.md)를 따른다. **현재는 설계이며 자동화는 구현되지 않았다.**

## 다중 프로젝트 배치

1. 중앙 Dispatcher가 허용 Project 목록에서 승인 Issue/PR/Docs/CI를 수집.
2. 우선순위/의존성/현재 상태/충돌 및 가용 모델 슬롯을 평가.
3. **동시 실행 가능한 Issue 집합**을 선택. 예: A#11, B#42, C#7. 각 Job은 격리.
4. 각 CI Job 시작 시 그 Issue의 최신 revision, PR HEAD, 변경 범위와 현재 부하를 재검증.
5. 각 Job은 한 번의 IMPLEMENT/FIX/VERIFY/REVIEW만 수행하고 Issue/PR/CI에 결과 보고.
6. 다음 Dispatcher 주기에서 새 상황으로 동시 실행 가능한 Task를 다시 산정.

**동시에 여러 프로젝트를 수행하면서도 같은 Issue에 두 Writer를 붙이지 않는다.** 여러 저장소의 concurrency를 하나의 중앙 CI에서 관리하거나 최소 잠금 장치를 별도로 검증한다.

## 반복 개선과 종료

- 테스트 또는 독립 Reviewer가 실패하면 승인된 기존 Issue Scope 안에서 다음 시도 후보 생성.
- 평가 기준/필수 테스트를 우회해 PASS를 만들어내는 동작 차단.
- AC 전체 통과 및 현재 SHA 검증 완료 시 **Needs Review** (자동 병합 아님).
- Cycle 예산 소진, 회귀/보안 위반, 같은 실패 지속, 명세 모순, 외부 쓰기 상태 불명확 시 STOP/NEEDS_INPUT.
- 수동 중단, Capacity 제한, 야간 종료 후에도 Issue/PR/CI의 증거와 다음 행동이 유지되도록 설계.

## Morning Brief 예시 (실제 실행 결과 아님)

~~~text
Night window: Example 22:00–07:00
Projects in scope: 3
Parallel peak jobs: 3 (within configured limits)
Project A: 2 AC verified; 1 AC requires UI review — NEEDS_INPUT
Project B: CI and independent review PASS at commit <sha> — NEEDS_REVIEW
Project C: regression found; original accepted candidate preserved — BLOCKED
Director decisions: A evidence review, B exact-SHA approval, C priority reset
~~~

요약은 **CI Run/PR/SHA/AC Evidence 링크**로 확인 가능해야 한다. 스스로 주장한 품질 향상은 검증 실적으로 계산하지 않는다.

## 최종 실증 조건

- 샘플 독립 프로젝트 3개를 동시에 실행하고 전역/모델/프로젝트 슬롯 상한 준수.
- 모델 또는 CI의 우선 업무 부하를 높였을 때 신규 Dispatch가 중단됨을 확인.
- CI 강제 종료/재시도에도 같은 Issue의 두 Writer 중복/중복 PR 생성이 없음.
- 실패한 한 프로젝트만 중지되고, 다른 프로젝트는 승인·용량·안전 기준 안에서 계속 진행.
- 아침 요약에서 미검증 항목을 PASS로 표시하지 않음.

환경별 용량 판단은 CI와 모델 제공자의 지표·할당량 및 운영 정책을 검증한 뒤 활성화한다.
