# Issue Stage

**Issue Stage는 여러 저장소의 승인된 GitHub Issue를 개발 작업으로 배정하고, 코드 변경과 검사 결과를 Draft PR로 모아 주는 도구입니다.** 담당자는 작업 범위와 완료 조건을 정하고, 리뷰어는 변경된 코드를 확인합니다. 최종 병합과 배포는 사람이 결정합니다.

GitHub Enterprise Server(GHES)에서는 사내 Linux 호스트 한 대에 **폴링 러너**를 설치할 수 있습니다. 러너가 일정 간격으로 GHES에 접속해 변경을 확인하므로 GitHub Actions나 외부에서 들어오는 웹훅이 필요하지 않습니다.

## 어디서 시작할까요?

| 하고 싶은 일 | 시작점 | 필요한 환경 |
| --- | --- | --- |
| 동작과 결과를 먼저 보기 | [로컬 데모](docs/getting-started.md#1-로컬에서-결과-확인하기) | Linux, Git, Python 3.11 이상 |
| 라벨로 작업 할당·승인·중단 | [라벨 모드 사용법](docs/label-approval.md) | 프로젝트별 승인자와 허용 파일 최초 설정 |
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

[라벨 모드](docs/label-approval.md)를 켜면 **`agent:ready`로 할당 → 계획 댓글 확인 → `agent:approved`로 실행**합니다. `agent:stop`으로 중단합니다.

기본 설정에서는 운영자가 아래와 같이 Issue별로 승인합니다.

1. **요청자**가 [Issue 양식](templates/issue.md)에 목표, 수정할 파일과 완료 조건을 적고 `agent:ready` 라벨을 붙입니다.
2. **운영자**가 읽기 전용 조회 결과를 검토하고, 승인한 Issue의 내용 해시·기준 커밋·파일·시도 한도를 러너 설정에 기록합니다. 라벨만 붙이면 코드를 쓰지 않습니다.
3. **러너**가 게시 모드에서 OpenCode를 격리 실행합니다. 단위 테스트(UT), 사용자 흐름 검사(E2E), 문서 검사(Docs)를 통과하면 작업 브랜치와 Draft PR을 만들고 결과를 Issue에 남깁니다.
4. **독립 리뷰어**가 현재 커밋을 검토합니다. 변경 요청이 있으면 러너가 승인 범위와 남은 예산 안에서 재작업하고, 승인되면 검사를 다시 실행합니다.
5. **병합 담당자**가 최신 PR 커밋 SHA와 필수 검사, 승인 근거를 확인해 병합합니다. 러너의 `CHECKED`는 자동 병합 신호가 아닙니다.

기본값은 읽기 전용입니다. 실제 사내 GHES 버전과 모델 호환성은 운영 환경에서 확인해야 합니다. [설치·중지·복구 절차](docs/ghes-runner.md)와 [보안 기준](docs/security.md)을 먼저 확인하세요.

## 기능별 범위

- **Issue Mode**는 목표가 정해진 개별 작업을 다룹니다. [가상 야간 실행과 아침 보고](docs/issue-mode-mvp.md), [모델 파일럿](docs/m2-pilot.md), [품질 판정](docs/m3.md), [단일·다중 러너 실험](docs/m4.md)은 각각 독립적으로 재현할 수 있습니다. 실제 GHES 게시에는 별도 폴링 러너를 사용합니다.
- **Mission Mode**는 여러 Issue가 필요한 목표를 설계하고 승인받는 절차입니다. 현재 [설계 계약](docs/mission-mode.md)과 수동 운영 양식을 제공하며, 하위 Issue를 자동 생성·배정하는 기능은 아직 없습니다.

## 설계 문서

| 문서 | 내용 |
| --- | --- |
| [사용 시나리오](docs/use-cases.md) | Issue Mode와 Mission Mode의 목표·흐름·수락 기준 |
| [사용 방법](docs/getting-started.md) | 로컬 체험, GHES 첫 Issue, 수동 운영과 문제 해결 |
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

## 개발 및 검증

전체 검사에는 OpenSSL과 로컬 루프백 연결이 필요합니다.

```bash
python3 -m unittest discover -s tests
python3 checks/e2e.py
python3 checks/docs.py
```

[msalt-studio](https://github.com/msaltnet/msalt-studio)는 이 저장소를 고정 커밋의 서브모듈로 참조합니다. 이전 SQLite Runner와 Agent Adapter의 이력은 [파일럿 PR](https://github.com/msaltnet/issue-stage/pull/1)에 있습니다.
