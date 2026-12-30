# Issue Stage

**Issue Stage는 여러 저장소의 승인된 GitHub Issue를 개발 작업으로 배정하고, 코드 변경과 검사 결과를 Draft PR로 모아 주는 도구입니다.** 담당자는 작업 범위와 완료 조건을 정하고, 에이전트가 먼저 리뷰해 사람의 확인이 필요한지 판단합니다. 운영자가 허용한 저장소에서는 병합까지 진행하고, 배포는 사람이 결정합니다.

[**Issue Stage는 어떻게 동작하나요?**](docs/how-it-works.md)에서 전체 흐름과 단계별로 사람·에이전트·시스템이 맡는 일을 확인하세요.

GitHub Enterprise Server(GHES)에서는 사내 Linux 호스트에 **폴링 러너**를 설치할 수 있습니다. 러너가 일정 간격으로 GHES에 접속해 변경을 확인하므로 GitHub Actions나 외부에서 들어오는 웹훅이 필요하지 않습니다.

## 어디서 시작할까요?

| 하고 싶은 일 | 시작점 | 필요한 환경 |
| --- | --- | --- |
| 동작과 결과를 먼저 보기 | [로컬 데모](docs/getting-started.md#1-로컬에서-결과-확인하기) | Linux, Git, Python 3.11 이상 |
| Issue 상태별로 다음 담당자와 할 일 확인 | [라벨과 상태 전이 가이드](docs/label-approval.md) | 프로젝트별 승인자와 허용 파일 최초 설정 |
| 여러 Issue로 하나의 제품 목표 달성하기 | [Mission 단계와 역할별 예시](docs/how-it-works.md#mission-하나가-완료되기까지) · [Issue 양식](templates/mission.md) | 게시용으로 설정한 GHES 러너, 프로젝트의 `max_children` 설정 |
| 사내 저장소의 Issue 읽기 | [GHES 연결](docs/ghes-runner.md) · [설정 예제](deploy/ghes/runner.example.json) | GHES 접근 권한, 전용 계정의 토큰, 필요시 사내 CA |
| 승인한 Issue로 Draft PR 만들기 | [첫 Issue 진행 예시](docs/getting-started.md#2-ghes에서-첫-issue-진행하기) | 전용 Docker 환경, OpenCode와 모델, 프로젝트별 검사 명령 |
| 이 공개 저장소의 PR과 CI 확인 | [검토 목록](docs/issue-mode-mvp.md) · `python3 -m issue_stage.queue` | 인증된 GitHub CLI. 조회 대상은 `msaltnet/issue-stage`로 고정 |

## 토큰 없이 체험하기

저장소 루트에서 같은 터미널로 실행합니다. 외부 저장소에 쓰거나 모델을 호출하지 않습니다.

```bash
state=$(mktemp -d)
python3 -m issue_stage.shift demo --state-dir "$state"
python3 -m issue_stage.shift brief --state-dir "$state"
```

가상 프로젝트 세 개의 변경과 검사를 실행한 뒤 결과를 다시 읽습니다. 각 프로젝트에 `PASS`와 `REVIEW`가 함께 표시될 수 있습니다. 검사는 통과했지만 독립 리뷰 근거가 아직 없다는 뜻입니다. 이때 `approval_queue`는 비어 있습니다.

## 사내에서 사용하는 흐름

| 단계 | 에이전트와 시스템이 하는 일 | 사람이 하는 일 |
| --- | --- | --- |
| 요청 | `blocked by` 선행 Issue가 끝날 때까지 기다립니다. | Issue에 `human:ready`를 붙입니다. |
| 계획 | 승인이 필요한지 판단하고, 필요 없으면 바로 구현합니다. | 요청받은 경우 계획을 확인하고 `human:approved`를 붙입니다. |
| 구현과 리뷰 | 구현하고 검사한 뒤 Draft PR을 만들어 리뷰합니다. 코드가 바뀌면 다시 리뷰합니다. | 요청받은 경우 PR을 리뷰합니다. |
| 병합 | 사람의 리뷰가 필요 없다고 판단한 PR을 병합하고 Issue를 닫습니다. | 직접 리뷰한 PR을 병합합니다. |

**현재 단계는 Issue의 `agent:*` 라벨로 확인합니다.** 중단하려면 `human:stop`을 붙입니다. 자동 승인과 자동 병합은 기본으로 켜져 있으며 [프로젝트별로 끌 수 있습니다](docs/label-approval.md#운영자-최초-설정). [전체 상태 전이도](docs/how-it-works.md#issue-하나가-완료되기까지)와 [라벨별 동작 및 복구 방법](docs/label-approval.md)을 참고하세요.

기본값은 읽기 전용입니다. 실제 사내 GHES 버전과 모델 호환성은 운영 환경에서 확인해야 합니다. [설치·중지·복구 절차](docs/ghes-runner.md)와 [보안 기준](docs/security.md)을 먼저 확인하세요.

## 기능별 범위

- **Issue Mode**는 목표가 정해진 개별 작업을 다룹니다. [가상 야간 실행과 아침 보고](docs/issue-mode-mvp.md), [모델 파일럿](docs/m2-pilot.md), [품질 판정](docs/m3.md), [단일·다중 러너 실험](docs/m4.md)은 각각 독립적으로 재현할 수 있습니다. 실제 GHES 게시에는 별도 폴링 러너를 사용합니다.
- **[Mission Mode](docs/how-it-works.md#mission-하나가-완료되기까지)**에서는 Issue에 `human:mission`을 함께 붙이면 에이전트가 하위 Issue를 만들어 진행하고, 합친 결과를 사람이 검토해 병합합니다. 가상 GitHub와 실제 Git으로만 검증했으며 실제 GHES와 모델에서는 확인 전입니다.

## 설계 문서

| 문서 | 내용 |
| --- | --- |
| [사용 시나리오](docs/use-cases.md) | Issue Mode와 Mission Mode의 목표·흐름·수락 기준 |
| [사용 방법](docs/getting-started.md) | 로컬 체험, GHES 첫 Issue, Mission Issue, Issue 작성 스킬, 수동 운영과 문제 해결 |
| [Issue 작성 스킬](skills/issue-stage-issue/SKILL.md) | 에이전트와 대화하며 일반 Issue나 Mission Issue를 작성하는 절차. [설치와 사용](docs/getting-started.md#5-issue-작성-스킬-사용하기) |
| [Mission 계약](docs/mission-mode.md) | 승인, 하위 Issue의 권한, 한도, 통합 검증과 완료 조건 |
| [Mission Issue 개선안](docs/mission-issue-proposal.md) | Mission Issue의 설계 이유와 결정, Issue 작성 스킬의 설계 |
| [PRD](docs/prd.md) | 사용자 목표, 범위, 기능 및 최종 수락 기준 |
| [ADR-001](docs/adr-001-issue-first.md) | Issue-first 선택 이유 및 기존 구현 폐기 |
| [Architecture](docs/architecture.md) | 병렬 프로젝트 운영과 매 실행 오케스트레이션 |
| [Run contract](docs/run-orchestration-contract.md) | 상태 조회·결정·실행·결과 기록 규약 |
| [Quality gates](docs/quality-gates.md) | AC 기반 엄격한 품질 판정 및 Done Gate |
| [Night shift](docs/night-shift.md) | 야간 용량·동시성·복구 |
| [Security](docs/security.md) | 환경별 보안 경계와 승인 |
| [Roadmap](docs/roadmap.md) | 검증 가능한 단계별 구현 계획 |

## 작성 템플릿

- [Mission Issue 양식](templates/mission.md)
- [Mission 진행·아침 보고](templates/mission-report.md)
- [Issue 계약](templates/issue.md)
- [실행 결과 보고](templates/run-report.md)
- [PR 검증 보고](templates/pr.md)

## 개발 및 검증

전체 검사에는 OpenSSL과 로컬 루프백 연결이 필요합니다.

```bash
python3 -m unittest discover -s tests
python3 checks/e2e.py
python3 checks/docs.py
```

[msalt-studio](https://github.com/msaltnet/msalt-studio)는 이 저장소를 고정 커밋의 서브모듈로 참조합니다. 이전 SQLite Runner와 Agent Adapter의 이력은 [파일럿 PR](https://github.com/msaltnet/issue-stage/pull/1)에 있습니다.
