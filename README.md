# Issue Stage

**One Director. Many Projects. Parallel Agents. Verified Quality.**

> 2026-12-16 — 새 설계 기준선. **Issue-first · PR-driven · CI-executed · Orchestrate-before-every-run**.
> 이 저장소는 가상 프로젝트의 **Issue Mode MVP**와 실제 Issue Stage PR의 읽기 전용 검토 목록을 제공한다. 운영 저장소의 자동 개발과 배포는 활성화하지 않는다. 이전 SQLite Runner와 Agent Adapter의 이력은 [파일럿 PR](https://github.com/msaltnet/issue-stage/pull/1)에 보존한다.

## GitHub Enterprise Server에서 Actions 없이 실행

[GHES 폴링 러너 설치와 운영 가이드](docs/ghes-runner.md)와 [설정 예제](deploy/ghes/runner.example.json)를 제공한다. 읽기 전용으로 시작하고, 승인된 Issue에만 격리된 OpenCode 실행·검사·Draft PR 게시를 활성화할 수 있다. 실제 사내 서버와 모델 호환성은 별도로 확인해야 한다.

## 빠른 시작

Linux 저장소 루트에서 Git과 Python 3.11 이상으로 실행한다.

```bash
state=$(mktemp -d)
python3 -m issue_stage.shift demo --state-dir "$state"
python3 -m issue_stage.shift brief --state-dir "$state"
```

[Issue Mode MVP 실행 가이드](docs/issue-mode-mvp.md)에서 시간·부하 제한, 재시작, 독립 검증 자료 연결과 실제 GitHub 검토 목록을 확인한다. [세 러너 파일럿](docs/m4.md)은 PR마다 가상 프로젝트의 실패 격리와 재시도를 확인한다.

## 제품 목표

한 명의 Director가 여러 소프트웨어 프로젝트의 목표·우선순위·완료 조건을 관리하고, **여러 프로젝트의 Agent가 동시에 작업**하며, 승인된 범위에서 밤새 반복적으로 구현·검증·개선한다. Director는 다음 날 **완료 증거와 의사결정이 필요한 일**만 검토한다.

- **Goal ownership**: 무엇을 만들지와 완료 기준은 사람이 결정한다.
- **Concurrent portfolio**: 독립 프로젝트 Issue를 가용 모델·CI 용량에 맞춰 **병렬** 수행한다.
- **Every-run orchestration**: 각 실행 시작 시 Issue/PR/Checks/Docs를 다시 읽어 지금 필요한 **한 단계**를 결정한다.
- **Evidence-first quality**: 완료 조건별 테스트와 검증 증거, 독립 리뷰, 정확한 Commit SHA 없이는 완료로 인정하지 않는다.
- **Durable by Git**: 목표는 Issue, 변경 후보는 PR/Commit, 실행 증거는 CI/Issue Summary, 재사용할 지식은 Markdown Docs.
- **Environment choice**: 공개·비공개 저장소에서 같은 승인과 검증 절차를 적용하고, Git 호스트·CI 러너·모델은 운영자가 선택한다. 프로젝트 데이터는 허용된 범위에서만 처리한다.

## 두 가지 핵심 사용 시나리오

| 모드 | 시작점 | 최종 결과 | 주요 특징 |
| --- | --- | --- | --- |
| **Issue Mode** | 이미 정의된 버그·기능·개선 Issue | 검증된 Draft PR, 사람 승인 후 병합 | **Idea → Ready → Implemented → Reviewed → Verified → Done**; 독립 Reviewer와 UT/E2E/Docs 병렬 검증 |
| **Mission Mode** | 제품 또는 큰 기능의 목표 | 설계 문서, 승인된 Child Issue 계획, 통합 구현/QA, 최종 승인 PR | **요구사항·아키텍처 설계 → Design Gate(사람 승인) → 의존성 순차 실행 → 전체 통합 검증**; 여러 밤에 걸쳐 계속 진행 |

Mission Mode는 별도 프레임워크가 아니다. **Mission = 상위 Issue + 승인된 PRD/TRD/작업 계획 + 연결된 하위 Issues**이며, 각 하위 작업은 동일한 Issue Mode와 Quality Gates를 재사용한다. 독립 작업은 병렬, 선행 의존성이 있는 작업은 순차적으로 진행한다. 최종 Mission 완료는 **통합된 최종 SHA에서 독립 리뷰와 UT/E2E/Docs 전체 PASS**를 별도 확인해야 한다.

**시작하기:** [두 모드의 목표·예시](docs/use-cases.md) · [지금 수동으로 사용하는 방법 / 향후 자동 실행 방법](docs/getting-started.md) · [Mission 실행 계약](docs/mission-mode.md)

> **현재 사용 가능 범위:** 공개 샘플로 계획·실행·검증·아침 보고를 실험할 수 있다. 실제 프로젝트별 승인과 운영 자원 연동, Mission Night Loop는 후속 범위다.

M2 모의 실행, 로컬 모델로 생성한 샘플 후보의 검증, 대상 Git·CI 환경 실증 절차는 [M2 파일럿 가이드](docs/m2-pilot.md)에 있다.

[M3 품질 판정 가이드](docs/m3.md)에서 독립 리뷰와 동일 SHA의 UT·E2E·Docs 증거를 검증하는 CLI와 PR 검증 절차를 확인할 수 있다.

## Issue Mode 공통 운영 흐름

1. **낮**: Director가 프로젝트마다 Issue에 Goal, Scope, Acceptance Criteria, 의존성, 예산을 쓰고 실행 대상·버전을 승인.
2. **야간 시작**: 중앙 CI Dispatcher가 허용된 프로젝트의 Issue/PR/CI/Docs 현황을 조회해 작업별 우선순위와 모델·CI 여유 용량 평가.
3. **병렬 배정**: 서로 충돌하지 않는 승인 Issue를 독립 CI Job으로 동시에 배정. 한 Issue당 동시 쓰기 실행은 최대 하나.
4. **매 실행 재판단**: 각 Job 시작 시 Issue revision, 현재 PR HEAD, 체크 결과, 작업 계획·승인을 다시 검증한 후 Implement/Fix/Test/Review/Report 중 한 단계 실행.
5. **증거 반영**: 결과와 실행 ID를 Issue Comment에 남기고, 코드 변경은 Draft PR에, 테스트/독립 리뷰는 같은 SHA의 Checks/Evidence에, 지속 지식은 문서 PR에 반영.
6. **반복·종료**: 목표/예산/품질 게이트에 따라 다시 실행하거나 중지. 에이전트 스스로 승인·병합·배포하지 않음.
7. **아침**: 진행 중/검토 필요/차단된 일과 품질 개선 전후의 증거를 Git UI 또는 요약 문서로 확인.

## Reviewed 이후 병렬 Verification Barrier

Stage는 **Idea → Ready → Implemented → Reviewed → Verified → Done**으로 진행한다. **Blocked는 어느 Stage에서든 발생할 수 있는 별도 예외 상태**이며 원래 Stage를 보존한다.

Reviewed 상태가 되면 **UT Verified / E2E Verified / Doc Verified**의 세 작업을 **독립적인 CI 검증으로 병렬 실행**한다. 이들은 별도 Issue Stage가 아니라 **같은 후보 SHA에 연결된 검증 결과**다.

- 각 검증 결과: PENDING / RUNNING / PASS / FAIL / BLOCKED / STALE.
- **세 검증이 모두 PASS**이고 독립 Reviewer 및 필수 CI도 현재 PR HEAD와 일치해야 Verified로 전이.
- 단 하나라도 FAIL/미실행/차단/오래된 SHA라면 Verified 불가. 수정으로 SHA가 바뀌면 세 검증과 리뷰를 새 SHA에서 다시 수행.
- Verified 이후 인간 승인과 실제 PR 병합을 확인하면 Done.

[Verification Fan-out/Fan-in 계약](docs/verification-fanout.md)

## 3가지 절대 계약

1. **Issue에 적힌 명시적 완료 조건(AC)은 실행 중 바꾸지 않는다.** 수정 시 사람의 재승인 필요.
2. **실제 CI/테스트·독립 리뷰의 근거가 없으면 Done이 아니다.** 반복 실행 횟수나 모델의 자기 평가는 품질 지표가 아니다.
3. **여러 프로젝트를 동시에 실행하되, 같은 Issue의 쓰기 Run 중복 및 허용 경로 충돌은 금지**한다. 중앙 배정과 재확인, 자원 상한, 긴급 정지가 필요하다.

## 최종 성공 기준

- **Issue Mode**: 독립 에이전트 역할과 객관적 CI/AC 검증으로 개별 변경을 현 SHA 기준 Verified까지 도달하게 하고 사람 승인 후 Done.
- **Mission Mode**: 설계/계획을 먼저 검토·승인하고, 여러 유한 야간 실행에서 Child Issue들을 의존성 순서대로 처리. 최종 통합 SHA의 UT/E2E/Docs와 전체 Mission AC를 검증하여 결과물을 제시.


- 승인된 **서로 다른 3개 이상 프로젝트**의 Issue를 실제로 동시에 처리하고, 모델·CI 예산 안에서 완료 또는 안전한 중단까지 진행.
- 각 후보 PR은 **AC별 검증 증거·필수 CI·독립 리뷰·현재 SHA 일치**를 갖추고, 모든 필수 항목 통과 시에만 Needs Review 진입.
- 실패/정체/야간 종료/자원 부족/실행기 재시작 후에도 작업 상태와 증거가 Issue·PR·CI에 남아 중복 변경 없이 다음 실행에서 재평가 가능.
- 프로젝트 정책 위반·데이터 유출·무승인 병합/배포 **0건**.
- 아침에 Project별 진척, 실패 원인, 개선 근거, 결정이 필요한 항목을 한눈에 검토.

## 설계 문서

| 문서 | 내용 |
| --- | --- |
| [사용 시나리오](docs/use-cases.md) | Issue Mode와 Mission Mode의 목표·흐름·수락 기준 |
| [사용 방법](docs/getting-started.md) | 현재 수동 운영과 향후 자동 실행 구분, 단계별 시작 가이드 |
| [Mission 계약](docs/mission-mode.md) | 설계/승인/하위 Issue/순차 실행/통합 검증 |
| [PRD](docs/prd.md) | 사용자 목표, 범위, 기능 및 최종 수락 기준 |
| [ADR-001](docs/adr-001-issue-first.md) | Issue-first 선택 이유 및 기존 구현 폐기 |
| [Architecture](docs/architecture.md) | 병렬 프로젝트 운영과 매 실행 오케스트레이션 |
| [Run contract](docs/run-orchestration-contract.md) | 상태 조회·결정·실행·결과 기록 규약 |
| [Quality gates](docs/quality-gates.md) | AC 기반 엄격한 품질 판정 및 Done Gate |
| [Night shift](docs/night-shift.md) | 야간 용량·동시성·복구 |
| [Security](docs/security.md) | 환경별 보안 경계와 승인 |
| [Roadmap](docs/roadmap.md) | 검증 가능한 단계별 구현 계획 |

## 작성 템플릿

- [Mission 상위 Issue 계약](templates/mission.md)
- [Mission 진행·아침 보고](templates/mission-report.md)
- [Issue 계약](templates/issue.md)
- [실행 결과 보고](templates/run-report.md)
- [PR 검증 보고](templates/pr.md)

## 구현 상태

**M1 Portfolio Orchestration Dry Run.** Python 3.11 이상에서 가상 프로젝트 세 개의 로컬 스냅샷을 읽고 실행 후보와 보류 사유를 JSON으로 출력한다.

~~~sh
python3 -B -m issue_stage plan fixtures/portfolio.json
python3 -m unittest discover -s tests -v
~~~

공개 샘플에서 고정 변경, GitHub Actions 검사, Draft PR 게시를 확인했다. 로컬 모델 파일럿에서는 샘플 카탈로그 후보를 검증한다. 자동 게시, 운영 CI의 에이전트 실행, 스케줄링과 용량 모니터링은 구현 전이다. [실증 기록](docs/m2-pilot.md#공개-github-실증-기록)

[msalt-studio](https://github.com/msaltnet/msalt-studio)는 이 저장소를 고정 커밋의 서브모듈로 참조한다. 각 저장소는 자체 운영 계약과 상태를 관리한다. 실행 대상은 운영자가 허용한 Git 호스트, CI 러너와 모델로 구성한다.

[M4 동시 실행 파일럿](docs/m4.md)은 임시 Git 저장소 3개의 쓰기 구간과 실패 격리를 측정한다.
