# Issue Stage 시작하기

Issue Stage는 작업 요청을 Issue로 받고, 변경 결과를 Pull Request(PR)로 전달합니다. **먼저 로컬 데모로 결과를 읽는 법을 익힌 다음, 사내 저장소에서는 읽기 전용으로 연결을 확인하세요.** 두 환경의 명령은 서로 다릅니다.

[전체 흐름과 역할별 안내](how-it-works.md)에서 실행 승인, PR 리뷰, 병합을 누가 언제 진행하는지 확인하세요.

## 1. 로컬에서 결과 확인하기

Linux에서 Git과 Python 3.11 이상을 준비합니다. 이미 저장소가 있으면 해당 루트로 이동하세요.

```bash
git clone https://github.com/msaltnet/issue-stage.git
cd issue-stage
```

먼저 어떤 작업을 선택할지 확인합니다. 이 명령은 가상 입력만 읽습니다.

```bash
python3 -m issue_stage plan fixtures/portfolio.json
```

`decisions`는 모든 Issue의 다음 단계와 이유입니다. `run_plans`에는 실행 조건을 통과한 항목만 들어갑니다. 예제에서 Atlas 1번은 리뷰, Beacon 1번은 검증, Canopy 1번은 구현 대상입니다. Atlas 2번은 수정 경로가 겹쳐 `WAIT`입니다.

이제 세 프로젝트 모두 구현할 수 있는 별도 가상 입력으로 실행합니다.

```bash
state=$(mktemp -d)
python3 -m issue_stage.shift demo --state-dir "$state"
python3 -m issue_stage.shift brief --state-dir "$state"
```

| 출력 | 읽는 법 |
| --- | --- |
| `projects[].issue`와 `head` | 어떤 Issue에서 어떤 커밋을 만들었는지 보여 줍니다. |
| `checks` | UT·E2E·Docs 결과를 각각 확인합니다. |
| `decision: REVIEW` | 독립 리뷰가 필요합니다. 검사 통과만으로는 승인 대상에 오르지 않습니다. |
| `approval_queue` | 독립 증거와 현재 커밋을 대조한 뒤 사람이 검토할 가상 후보입니다. 기본 예제에서는 비어 있습니다. |

같은 `$state`에서 `demo`를 다시 호출하면 기존 작업을 재사용합니다. 새 동시 실행을 확인할 수 없어 `HOLD`와 종료 코드 1이 나올 수 있습니다. 결과만 보려면 `brief`를 사용하세요. [실행 시간과 부하를 바꾸는 예제](issue-mode-mvp.md)도 있습니다.

## 2. GHES에서 첫 Issue 진행하기

운영자는 [라벨 승인 정책](label-approval.md)에 승인자 ID, 허용 파일, 시도 한도를 설정하고 자동 승인과 자동 병합을 켤지 정합니다. 처음에는 둘 다 `false`로 두고 시작하기를 권합니다.

### 요청자 — 작업을 작게 정의하기

예를 들어 빈 목록의 항목 수 계산 오류를 수정하려면 아래 본문으로 Issue를 만들고 `human:ready`를 붙입니다. 먼저 끝나야 하는 Issue가 있으면 GitHub의 `blocked by`로 지정합니다. 본문을 직접 쓰는 대신 [Issue 작성 스킬](#5-issue-작성-스킬-사용하기)과 대화하며 만들 수도 있습니다.

```markdown
## Goal
빈 목록을 전달하면 예외 없이 0을 반환합니다.

## Scope
- src/item.py

## Acceptance Criteria
- AC-1: 빈 목록이면 0, 항목 두 개면 2를 반환합니다.
```

### 운영자 — 읽기 전용으로 확인하기

[GHES 설치 가이드](ghes-runner.md)에 따라 설정 파일과 인증 정보를 준비합니다. `runner.publish`는 `false`로 두고 아래 명령을 실행합니다.

```bash
python3 -m issue_stage.runner once --config deploy/ghes/config/runner.json --log-dir .runner-logs
```

`PENDING`이면 러너가 할당을 확인한 상태입니다. 읽기 전용에서는 계획 댓글을 게시하지 않습니다. 전용 Docker 환경과 모델 접근 정책, 검사 명령, 리뷰어를 확인한 뒤 `runner.publish`를 `true`로 설정합니다.

### 운영자 — 실행하고 상태 확인하기

호스트에서 직접 운영할 때 아래 명령을 씁니다. [Docker Compose 방식](ghes-runner.md#docker-compose)도 있습니다.

```bash
python3 -m issue_stage.runner start --config deploy/ghes/config/runner.json --log-dir .runner-logs
```

`start`는 터미널에서 계속 실행되며 러너가 죽거나 응답하지 않으면 다시 시작합니다. 멈추려면 Ctrl+C를 누르세요. 진행 상황은 GitHub의 `agent:*` 라벨이나 다른 터미널에서 확인합니다.

```bash
python3 -m issue_stage.runner status --log-dir .runner-logs
```

### 승인자 — 요청받은 계획 확인하기

`agent:planned`가 붙으면 승인이 필요하다는 뜻입니다. 계획 댓글에서 이유, 파일, 기준 SHA와 시도 한도를 확인한 뒤 `human:ready`를 유지하고 `human:approved`를 추가합니다. 중단하려면 `human:stop`을 붙입니다.

### 리뷰어 — 요청받은 PR 확인하기

`agent:needs-review`가 붙으면 사람의 리뷰가 필요하다는 뜻입니다. 에이전트의 리뷰 결과와 이유는 PR 댓글에 있습니다.

- 작업 브랜치는 `issue-stage/7`처럼 Issue 번호로 구분합니다. 허용 파일만 바뀌었는지, 완료 조건을 충족하는지 확인합니다.
- 수정이 필요하면 지정된 리뷰어가 **Changes requested** 리뷰를 제출합니다. 줄 단위 댓글도 에이전트에 전달됩니다. 일반 댓글만으로는 재작업을 시작하지 않습니다.
- **Approve**하면 러너가 같은 커밋에서 세 검사를 다시 실행하고 `agent:checked`로 바꿉니다.
- 사람이 리뷰한 PR은 사람이 병합합니다. [검증 기준](quality-gates.md)에 따라 현재 SHA, 완료 조건과 필수 CI를 확인하세요. 러너는 병합을 확인하면 Issue를 닫습니다.

## 3. 진행이 멈췄을 때

| 상황 | 먼저 확인할 것 |
| --- | --- |
| 첫 조회 후 Issue가 보이지 않음 | 대상 저장소·열린 상태·`human:ready` 라벨과 프로젝트의 `label_approval` 설정을 확인하세요. |
| `agent:waiting` | `blocked by`로 지정한 선행 Issue가 완료로 닫혔는지 확인합니다. |
| `agent:blocked` | 댓글의 원인을 해결하고 `agent:blocked`를 떼면 이어서 진행합니다. |
| `agent:checked`인데 병합이 안 됨 | `agent:auto-merge`가 있으면 CI나 선행 Issue를 기다립니다. 없으면 사람이 병합할 차례입니다. |
| `OUTSIDE_WINDOW` | 설정한 시간대와 시작·종료 시각을 확인합니다. |
| `HOLD` | GitHub나 실행 환경 오류입니다. 러너가 다음 주기에 다시 시도합니다. 계속되면 `runner.log`를 확인하세요. |

공개 저장소용 `python3 -m issue_stage.queue`는 **사내 GHES를 조회하지 않습니다**. 사내에서는 러너의 `status`와 대상 저장소의 Issue·PR을 함께 확인합니다.

## 4. 여러 작업이 필요한 목표 맡기기

PR 하나로 끝나지 않는 목표는 **Mission Issue**로 맡깁니다. 에이전트가 하위 Issue를 만들어 진행하고, 사람은 처음의 승인과 마지막 병합, 그리고 도중에 요청받은 일을 맡습니다. 먼저 일반 Issue 하나를 끝까지 진행해 보고 시작하세요.

1. 운영자가 프로젝트에 `max_children`을 [설정](label-approval.md#운영자-최초-설정)하고 `human:mission`과 `agent:delegated` 라벨을 만듭니다. 봇에는 Issue 생성 권한을 줍니다.
2. 요청자가 [Mission 양식](../templates/mission.md)으로 Issue를 만듭니다. 전체 작업에 필요한 파일과 합친 결과의 완료 조건을 적습니다.
3. 승인자가 `human:mission`을 붙이고 이어서 `human:ready`를 붙입니다.
4. 하위 Issue에서 승인이나 리뷰를 요청하면 [2번](#2-ghes에서-첫-issue-진행하기)과 같은 방법으로 답합니다. [사람이 병합해야 하는 하위 PR](label-approval.md#하위-issue)도 있습니다.
5. Mission이 `agent:needs-review`가 되면 지정된 리뷰어가 합친 PR의 전체 변경을 확인합니다. Approve 뒤 `agent:checked`가 되면 사람이 병합합니다.

[CSV 다운로드 예시](how-it-works.md#mission-하나가-완료되기까지)에서 전체 흐름을, [Mission Issue 안내](label-approval.md#mission-issue)에서 중지와 재개 방법을 확인하세요.

## 5. Issue 작성 스킬 사용하기

[Issue 작성 스킬](../skills/issue-stage-issue/SKILL.md)은 에이전트가 대화로 요청을 구체화해 일반 Issue나 Mission Issue로 등록하게 합니다. 이미 있는 Issue를 고칠 때도 씁니다. 스킬은 사용자 본인 계정으로 로그인한 GitHub CLI(`gh`)를 사용합니다.

### 설치하기

이 저장소의 루트에서 사용하는 도구에 맞는 명령을 실행합니다. 스킬은 파일 여러 개로 이루어져 있으므로 **폴더 전체를 복사하세요.** 업데이트할 때도 같은 명령을 실행합니다.

Claude Code:

```bash
mkdir -p ~/.claude/skills && cp -r skills/issue-stage-issue ~/.claude/skills/
```

OpenCode:

```bash
mkdir -p ~/.agents/skills && cp -r skills/issue-stage-issue ~/.agents/skills/
```

Codex:

```bash
mkdir -p ~/.agents/skills && cp -r skills/issue-stage-issue ~/.agents/skills/
```

한 프로젝트에서만 쓰려면 `~` 대신 그 프로젝트의 루트에 복사합니다. 다른 도구에서는 에이전트에게 `SKILL.md`를 직접 읽게 하세요.

### 사용하기

대상 저장소에서 에이전트에게 요청합니다.

```text
issue-stage-issue 스킬로 "검색 결과를 CSV로 내려받게 해 줘"를 이슈로 만들어 줘.
```

**등록과 실행은 따로 확인합니다.** 먼저 제목과 본문을 보고 등록할지 정하고, 등록된 뒤에 실행 라벨을 붙일지 정합니다. 실행 라벨은 등록된 승인자가 붙여야 승인으로 인정됩니다.

스킬은 운영자 설정을 읽지 못합니다. 바꿀 파일이 `allowed_files`에 있는지, Mission이면 `max_children`이 설정되어 있는지는 운영자에게 확인하세요.

### 확인한 범위

새 에이전트에게 스킬을 주고 연습용 저장소와 가짜 `gh`로 일반 Issue 작성, Mission Issue 작성, 승인된 Issue 수정을 시험했습니다. **이 스킬로 실제 GHES에 Issue를 등록해 본 적은 아직 없습니다.**

## 6. 러너 없이 운영하기

러너 없이도 [Issue 양식](../templates/issue.md)으로 목표와 범위를 승인한 후 변경을 Draft PR로 제출할 수 있습니다. 독립 리뷰와 UT·E2E·Docs의 결과 및 링크를 [PR 양식](../templates/pr.md)에 기록하고 [실행 요약](../templates/run-report.md)을 남깁니다. 실제 승인과 병합을 확인한 뒤에만 Done으로 표시합니다.

[Mission 계약](mission-mode.md) · [보안 기준](security.md) · [로드맵](roadmap.md)
