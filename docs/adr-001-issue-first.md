# ADR-001 — Issue-first, PR-driven, CI-executed

**Status: Accepted direction / implementation pending · 2026-12-16**

## 배경

기존 구현은 로컬 SQLite Ledger, 자체 Runner/Agent Adapter, 단일 머신 Workflow를 중심으로 출발했다. 장시간 작업의 상태를 제어하는 데 유용했지만 여러 사내 프로젝트에서 **Git Issue/PR/CI/Docs와 별도 상태 정본**이 생겼고 유지보수 비용이 증가했다.

새 요구사항은 **한 명이 여러 프로젝트를 동시에 운영**, **매 실행마다 현 상태를 기반으로 다음 일을 결정**, **엄격한 완료 기준으로 품질 검증**, **남는 야간 GPU 자원 활용**, **아침에 승인만 확인**이다.

## 결정

**Issue = 목표/Scope/AC/승인 버전. PR + commit = 변경 후보. CI + PR Checks = 검증. Issue Run Summary = 실행 이력. Docs = 오래 쓸 지식.**

1. Git/CI가 운영 데이터의 **정본**이다. 처음부터 다른 Task DB/상주 Worker/API 서버/전용 웹 UI를 만들지 않는다.
2. **중앙 Dispatcher가 여러 저장소의 Issue를 조회하고 독립 Task를 병렬 배정**한다. CI Runner는 실제 OpenCode/Claude Code CLI를 직접 호출한다.
3. **매 CI Execution 시작 때 Orchestrator가 최신 스냅샷을 다시 읽고** 다음 한 단계만 수행한다. 어제의 Agent 대화/계획은 권위 있는 상태가 아니다.
4. 실행 결과는 **Issue Comment와 PR/Checks**에 남기고 지속적인 설계 변화만 Docs PR로 축적한다.
5. 완료 선언은 **사전에 승인된 AC 각각의 객관적 증거 + 필수 CI + 독립 리뷰 + 현재 PR SHA**를 만족해야 한다. 미흡하면 재작업/차단/사람 질문으로 전이.
6. Night Shift는 자원 가용성을 확인해 best-effort로만 실행하고, 일반 업무 부하가 증가하면 안전하게 양보한다.

## 동시성과 단일 정본의 실제 제약

- 한 저장소의 CI concurrency 설정은 여러 저장소에 걸친 **전역 분산 잠금이 아니다**.
- MVP에는 하나의 중앙 Dispatcher Repository/CI Workflow가 Portfolio-wide Queue를 계산하고, **중앙 실행 컨텍스트에서** Task별 고유 Concurrency Key를 적용하도록 한다.
- 각 Worker Job은 시작 전에 Issue 승인 revision, 현재 PR SHA, 기존 활성 CI Run을 readback. 동시 쓰기/미확인 원격 반영을 감지하면 작업 중단.
- CI가 제공하는 동시성·잠금 의미가 충분하지 않으면, **최소한의 잠금 조정 장치**를 도입한다. 별도 Task 정본을 도입하자는 의미가 아니다.
- 여러 프로젝트를 병렬 진행하는 것은 **각 Issue에 무제한 Agent를 동시 투입한다는 뜻이 아님**. 같은 Issue는 기본 단일 쓰기 Run, 테스트/리뷰는 SHA 고정 읽기 작업으로 병렬 가능.

## 운영 모드 확장 — Mission Mode

초기 Issue-first 결정은 개별 작업에 적용되는 **Issue Mode**를 정의한다. **Mission Mode**는 별도 DB/프레임워크를 만들지 않고 상위 Git Issue에 목표·승인된 PRD/TRD·하위 Issue 의존성 그래프·통합 완료 조건을 기록하여 여러 유한 실행으로 목표를 달성하는 확장이다.

Mission에는 독립 설계 리뷰와 **Director의 버전 고정 Design Gate**가 추가된다. 승인된 Child Issue만 기존 Issue Mode의 엄격한 State/QA 계약으로 실행한다. 선행 Verified 작업이 아직 병합되지 않았다면 승인된 격리 통합 전략이 있어야만 후속 작업이 가능하다. 최종 통합 후보는 별도로 전체 UT/E2E/Docs와 Mission AC를 재검증한다.

[두 사용 시나리오](use-cases.md) · [Mission 실행 계약](mission-mode.md) · [사용 가이드](getting-started.md)

## 직접 실행 모델의 한계

- 실행 **서비스/어댑터 계층을 직접 만들지 않는다**는 뜻이지 Runner가 필요 없다는 뜻은 아니다. CI Runner와 최소한의 Orchestration 스크립트는 필요하다.
- Claude Code는 사내 Gateway·라이선스·외부망 정책 검증 이후에만 선택 가능하며, OpenAI-compatible API만으로 곧바로 작동한다고 가정하지 않는다.
- 사내 Git/CI 제공 기능이 다르면 Issue/PR/CI 개념은 유지하되 Action syntax와 Lock 구현은 환경에 맞춰 검증한다.

## 의도하지 않는 것

Agent Framework 재구현, 자체 Task Dashboard 구축, 무한 Agent 간 대화, CI/테스트 검증을 Model 자기 평가로 대체, 무승인 Issue 생성·범위 확대·병합·배포.

## 기존 구현 처리

Issue Stage의 현재 기준선은 Issue-first 설계와 템플릿이다. 기존 **studio_runner/**, **tests/**, **examples/**와 Runner/Adapter/SQLite 상세 문서는 [파일럿 이관 PR](https://github.com/msaltnet/issue-stage/pull/1)에 보존한다.

이후 기능은 docs/roadmap.md 순서대로 **독립적인 작은 PR**로 다시 구현한다.
