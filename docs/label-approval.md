# GHES Issue Mode의 라벨과 실행 상태

[전체 시스템의 동작과 단계별 역할](how-it-works.md)에서 요청부터 병합까지의 흐름을 확인할 수 있습니다. 이 문서는 GitHub에서 사용하는 라벨과 GHES 러너의 동작을 설명합니다.

**Issue의 `agent:*` 라벨이 현재 단계입니다.** 사람은 `human:*` 라벨과 PR 리뷰로 지시하고, 러너는 매 주기 GitHub를 읽어 다음 단계를 진행합니다. 러너는 별도 장부를 두지 않습니다.

**에이전트가 먼저 판단합니다.** 계획 승인이나 PR 리뷰에 사람이 필요 없다고 판단하면 병합까지 진행하고, 필요하면 이유를 댓글로 남기고 기다립니다. 항상 사람이 확인하게 하려면 [설정](#운영자-최초-설정)에서 끌 수 있습니다.

## 사람이 붙이는 라벨

러너는 이 라벨을 붙이거나 떼지 않습니다.

| Issue 라벨 | 누가 언제 붙이나요? | 러너의 동작 |
| --- | --- | --- |
| `human:ready` | 열린 Issue에 목표·파일·완료 조건을 작성한 뒤 | 양식과 허용 범위를 확인하고 계획 댓글을 남깁니다. **등록된 승인자가 붙였을 때만** 에이전트가 승인이 필요한지 판단합니다. |
| `human:approved` | `agent:planned`인 Issue에서 등록된 승인자가 계획을 확인한 뒤 | 승인자와 승인 시각을 확인하고 구현을 시작합니다. |
| `human:mission` | 여러 PR이 필요한 목표에 등록된 승인자가 `human:ready`보다 먼저 | 에이전트가 하위 Issue를 만들어 진행합니다. 자세한 내용은 [Mission Issue](#mission-issue)에 있습니다. |
| `human:stop` | 작업을 멈추고 싶을 때 누구나 | 다른 모든 라벨보다 우선합니다. 실행 중인 작업을 중단하고 `agent:*` 라벨을 뗍니다. 이미 반영된 변경은 되돌리지 않습니다. |

**작업이 끝날 때까지 `human:ready`를 유지하세요.** 떼면 러너가 그 Issue를 놓습니다. 계획보다 먼저 붙인 `human:approved`는 인정하지 않으므로 뗐다가 다시 붙이세요.

## 러너가 붙이는 라벨

단계 라벨은 한 Issue에 하나만 유지합니다. 사람은 `agent:blocked`만 떼어 작업을 재개합니다.

| 라벨 | 의미 | 다음 차례 |
| --- | --- | --- |
| `agent:waiting` | `blocked by`로 지정한 선행 Issue를 기다립니다. | 선행 작업 담당자 |
| `agent:planned` | 계획에 사람의 승인이 필요합니다. | 승인자 |
| `agent:working` | 구현하거나 고치고 있습니다. | 러너 |
| `agent:verifying` | 에이전트가 리뷰하고 UT·E2E·Docs를 검사합니다. | 러너 |
| `agent:needs-review` | 사람의 PR 리뷰가 필요합니다. | 지정된 PR 리뷰어 |
| `agent:checked` | 리뷰와 검사를 마쳤습니다. | `agent:auto-merge`가 있으면 러너, 없으면 병합 담당자 |
| `agent:done` | 병합을 확인하고 Issue를 닫았습니다. | 없음 |
| `agent:blocked` | 진행할 수 없습니다. | 이유 댓글에 적힌 담당자 |

아래 라벨은 단계가 아니라 작업의 종류를 나타냅니다.

| 라벨 | 의미 |
| --- | --- |
| `agent:auto-approved` | 에이전트가 계획에 사람의 승인이 필요 없다고 판단했습니다. |
| `agent:auto-merge` | 에이전트가 현재 커밋에 사람의 리뷰가 필요 없다고 판단했습니다. |
| `agent:delegated` | Mission을 진행하면서 러너가 만든 하위 Issue입니다. 떼면 진행이 멈춥니다. |

**`agent:*` 라벨을 직접 붙여도 작업이 진행되지는 않습니다.** 러너는 승인자의 라벨 이력, 계획과 리뷰 댓글, PR의 실제 상태를 다시 확인하고 맞지 않는 단계 라벨을 바로잡습니다. `agent:blocked`만 예외로, 붙이면 멈추고 떼면 재개합니다.

## 계획 승인

아래 조건을 모두 만족하면 에이전트가 승인이 필요한지 판단합니다. 하나라도 빠지면 `agent:planned`에서 승인자를 기다립니다.

1. `auto_approve`가 켜져 있습니다. 기본값은 켜짐입니다.
2. 등록된 승인자가 `human:ready`를 붙였습니다.
3. 그 뒤로 제목과 본문이 바뀌지 않았습니다.

목표가 모호하거나, 권한·개인정보·데이터 형식·공개 API·의존성·배포가 바뀌거나, 테스트로 확인할 수 없는 작업은 사람에게 묻습니다. 전체 기준은 [계획 지침](../issue_stage/runner/prompts/plan.md)에 있습니다.

본문이나 프로젝트 설정이 바뀌면 새 계획이 필요합니다. PR이 이미 있으면 그대로 이어서 사용합니다.

구현을 시작하기 전에 기준 브랜치만 바뀌었다면 **사람의 승인은 유지되고**, 에이전트가 자동 승인한 계획은 새 기준으로 다시 판단합니다. 승인자가 본 것과 다른 기준에서 시작하면 시작 댓글에 그 커밋을 적습니다.

## 리뷰와 병합

구현과 분리된 에이전트 실행이 PR을 읽기 전용으로 리뷰하고 결과를 PR 댓글로 남깁니다. [리뷰 지침](../issue_stage/runner/prompts/review.md)이 판단 기준입니다.

| 리뷰 결과 | 다음 |
| --- | --- |
| 수정 필요 | 시도 한도 안에서 고치고 다시 리뷰합니다. |
| 사람 리뷰 필요 | `agent:needs-review`에서 기다립니다. 지정된 리뷰어가 **현재 커밋**에 Approve하면 같은 커밋을 다시 검사하고, **병합은 사람이** 합니다. |
| 사람 리뷰 불필요 | 아래 조건을 확인하고 러너가 병합합니다. |

- 지정된 리뷰어가 **Changes requested**를 제출하면 재작업합니다. 이후 병합은 사람이 합니다. 다른 사람이 제출하면 재작업은 하지 않지만 자동 병합은 멈춥니다. 일반 댓글은 지시로 보지 않습니다.
- **커밋이 바뀌면 리뷰와 검사를 처음부터 다시 받습니다.** 기준 브랜치가 바뀌면 러너가 PR 브랜치에 합치므로 이때도 다시 받습니다.
- 자동 병합은 `auto_merge`가 켜져 있고, 승인이 유효하고, 현재 커밋의 검사와 CI가 통과하고, 변경이 허용 파일 안에 있고, 선행 Issue가 모두 끝났을 때만 합니다. CI가 새로 시작될 수 있도록 push나 Draft 해제 뒤 90초를 기다립니다. 검토한 SHA를 지정하므로 그사이 커밋이 바뀌면 GitHub가 거부합니다.
- 브랜치 보호가 사람의 승인을 요구하면 우회하지 않고 `agent:needs-review`로 바꿉니다.

## 구현 순서

GitHub Issue의 **`blocked by`** 관계를 따릅니다. 선행 Issue가 **완료로 닫히면** 다음 주기에 시작합니다. PR이 열렸거나 검사를 통과한 것만으로는 시작하지 않습니다. 선행 Issue가 "계획 없음"으로 닫혔거나 관계가 순환하면 `agent:blocked`가 됩니다.

이 기능은 GHES 3.19 이상에서 동작합니다. 그보다 낮은 버전에서는 순서를 적용하지 않으며, 진행 파일에 `"dependencies": false`로 표시됩니다. 본문에 글로 적은 순서는 읽지 않습니다.

## 요청자용 Issue 본문 예시

```markdown
## Goal
빈 목록을 조회해도 오류가 발생하지 않게 한다.

## Scope
- src/item.py

## Acceptance Criteria
- AC-1: 빈 목록을 입력하면 빈 목록을 반환한다.
- AC-2: 기존 정상 입력의 결과를 유지한다.
```

제목과 본문은 모두 승인 대상입니다. 위 세 제목을 그대로 쓰고 Scope에는 허용된 상대 파일 경로를 한 줄에 하나씩 적으세요. 완료 조건은 `- AC-1: 설명`부터 순서대로 작성합니다. 여러 PR이 필요한 목표는 같은 제목을 쓰는 [Mission 양식](../templates/mission.md)으로 작성합니다.

에이전트와 대화하며 작성하려면 [Issue 작성 스킬](../skills/issue-stage-issue/SKILL.md)을 사용하세요. [설치 방법](getting-started.md#5-issue-작성-스킬-사용하기)은 시작 가이드에 있습니다.

## Mission Issue

여러 PR로 나누어야 하는 목표는 Issue 하나에 `human:mission`을 함께 붙여 맡깁니다. 에이전트가 하위 Issue를 만들어 차례로 끝내고, 결과를 모은 PR 하나를 사람이 검토해 병합합니다. [전체 흐름과 예시](how-it-works.md#mission-하나가-완료되기까지)를 먼저 보면 이해하기 쉽습니다.

### 시작하기

1. 운영자가 프로젝트에 [`max_children`](#운영자-최초-설정)을 설정했는지 확인합니다.
2. [Mission 양식](../templates/mission.md)으로 Issue를 만듭니다. Scope는 하위 작업 전체가 바꿀 수 있는 파일의 한계입니다.
3. 등록된 승인자가 **`human:mission`을 먼저, `human:ready`를 나중에** 붙입니다. `human:ready`만 있는 동안 러너가 조회하면 일반 Issue로 시작할 수 있습니다.

두 라벨은 Mission이 끝날 때까지 유지합니다.

### 단계

단계 라벨은 일반 Issue와 같습니다. Mission에서 뜻이 다른 것만 적습니다.

| Mission의 라벨 | 진행 중인 일 | 사람이 할 일 |
| --- | --- | --- |
| `agent:planned` | 작업을 어떻게 나눌지 적은 계획이 승인을 기다립니다. | 승인자가 `human:approved`를 붙입니다. |
| `agent:working` | 하위 Issue를 만들거나, 만든 하위 Issue가 모두 닫히기를 기다립니다. | 하위 Issue가 승인, 리뷰나 [병합](#하위-issue)을 기다리면 그곳에서 처리합니다. |
| `agent:verifying` | 하위 결과를 모은 PR을 검사하고 리뷰합니다. | 없음 |
| `agent:needs-review` | 통합 결과가 리뷰를 기다립니다. | 지정된 리뷰어가 **전체 변경**을 확인하고 Approve나 Changes requested를 제출합니다. |
| `agent:checked` | 승인된 커밋의 재검사가 끝났습니다. | 병합 담당자가 Draft를 해제하고 병합합니다. |

**Mission의 PR은 `auto_merge`가 켜져 있어도 러너가 병합하지 않습니다.** 사람이 병합하면 러너가 Mission을 닫고 작업 브랜치를 지웁니다.

통합 검사가 실패하거나, 에이전트 리뷰 또는 지정된 리뷰어가 수정을 요구하면 고치는 하위 Issue를 새로 만듭니다.

- 리뷰어의 수정 요청은 그 요청으로 만들기로 한 하위 Issue가 모두 만들어지고, "계획 없음"으로 닫힌 것이 없을 때만 처리한 것으로 봅니다. 아니면 남은 내용을 다시 맡깁니다.
- **검사 실패를 고칠 에이전트는 실패한 검사의 이름만 받고 로그는 보지 못합니다.** 같은 실패가 반복되면 로그에서 찾은 원인을 Changes requested 리뷰로 적어 주세요.

### 하위 Issue

하위 Issue에는 `agent:delegated`가 붙고, 본문에 어느 Mission의 작업인지 적혀 있습니다. `human:ready`는 필요 없습니다. 각 하위 Issue는 이 문서의 일반 흐름대로 진행하며, PR은 기준 브랜치가 아니라 Mission의 작업 브랜치 `issue-stage/<Mission 번호>`로 병합합니다.

**하위 Issue가 `agent:checked`인데 `agent:auto-merge`가 없으면 사람이 그 PR을 Mission 브랜치에 병합해야 합니다.** 사람이 리뷰한 PR이거나 프로젝트가 `auto_merge: false`인 경우입니다. 병합할 때까지 Mission은 기다립니다.

**하위 Issue의 계획과 리뷰에서는 Mission 본문이 명시적으로 요구한 변경만으로 사람을 부르지 않습니다.** 예를 들어 Mission 본문에 공개 API 추가가 적혀 있으면 그것만으로는 묻지 않습니다. 본문에 없는 권한·개인정보·데이터 형식·공개 API·의존성·배포 변경이나, 모호하거나 테스트로 확인할 수 없는 작업은 그대로 사람에게 묻습니다. Mission 자신의 계획과 마지막 PR에는 일반 Issue의 기준을 씁니다. 전체 기준은 [하위 계획 지침](../issue_stage/runner/prompts/child-plan.md)과 [하위 리뷰 지침](../issue_stage/runner/prompts/child-review.md)에 있습니다.

**하위 Issue의 제목, 본문, `agent:delegated` 라벨은 고치지 마세요.** 고치면 멈춥니다.

| 바뀐 것 | 결과 | 되돌리는 방법 |
| --- | --- | --- |
| 제목이나 보이는 본문 | `agent:blocked`가 됩니다. | 원래 내용으로 되돌리고 `agent:blocked`를 뗍니다. GitHub 웹 편집기로 되돌려도 되지만, 줄바꿈 방식 외에는 공백까지 같아야 합니다. |
| `agent:delegated` 라벨이나 본문의 숨은 첫 줄 | 진행이 멈추고 **Mission의 하위 Issue 수에서도 빠집니다.** Mission은 이 작업을 기다리지 않고 다음으로 넘어갑니다. | 먼저 Mission이 같은 작업을 새로 만들었는지 확인합니다. 만들지 않았으면 라벨이나 첫 줄을 되돌리고, `agent:blocked`가 있으면 뗍니다. |

하위 Issue를 포기하려면 "계획 없음"으로 닫으세요. 에이전트가 그 사실을 보고 다른 방법을 정합니다. 되돌려도 다시 진행하지 않는 하위 Issue도 같은 방법으로 닫습니다.

하위 Issue를 숨기면 한도보다 많이 만들 수 있으므로 저장소 쓰기 권한은 신뢰할 수 있는 사람에게만 줍니다.

### 하위 Issue 한도

`max_children`은 한 번의 승인으로 만들 수 있는 하위 Issue 수입니다. "계획 없음"으로 닫은 것도 셉니다. 에이전트가 남은 수보다 많은 하위 Issue를 제안하면 아무것도 만들지 않고 `agent:blocked`가 됩니다. **승인자가 `agent:blocked`를 떼거나 Mission을 다시 승인하면** 그때부터 새로 셉니다. 하위 Issue마다 구현 시도는 `max_attempts`를 따로 적용합니다.

### 중지, 변경과 재개

| 하려는 일 | 방법과 결과 | 다시 시작하려면 |
| --- | --- | --- |
| Mission 전체 멈추기 | Mission에 `human:stop`을 붙입니다. 하위 Issue도 모두 멈춥니다. | 라벨을 떼고 승인자가 Mission의 `human:ready`를 뗐다가 다시 붙입니다. 하위 Issue는 따로 승인하지 않아도 됩니다. |
| 하위 Issue 하나만 멈추기 | 그 하위 Issue에 `human:stop`을 붙입니다. | 라벨을 뗍니다. 새 계획 댓글이 올라오면 승인자가 그 하위 Issue에 `human:approved`를 붙입니다. |
| 다음 하위 Issue만 막기 | Mission에 `agent:blocked`를 붙입니다. **이미 열린 하위 Issue는 계속 진행하고**, 하위 Issue를 정하는 중이었다면 그 작업까지는 만들어집니다. 바로 멈추려면 `human:stop`을 쓰세요. | 라벨을 뗍니다. |
| Mission 본문 고치기 | 새 승인을 받을 때까지 하위 Issue도 멈춥니다. | 승인자가 새 계획에 `human:approved`를 붙입니다. 열린 하위 Issue는 계획과 리뷰를 다시 받습니다. |
| Mission으로 진행하지 않기 | `human:mission`을 뗍니다. 하위 Issue가 멈추고 Mission도 `agent:blocked`가 됩니다. 하위 Issue를 만들기 전이라면 일반 Issue로 계획을 다시 세웁니다. | 승인자가 `human:mission`을 다시 붙이고 `agent:blocked`를 뗍니다. |

열린 하위 Issue가 남은 채 Mission을 병합하거나 닫으면 그 하위 Issue는 **열린 채로 멈춰 있습니다.** 필요 없으면 사람이 닫으세요.

## 운영자 최초 설정

[GHES 설치 안내](ghes-runner.md)에 따라 전용 봇과 실행 환경을 준비합니다. [설정 예제](../deploy/ghes/runner.example.json)의 해당 프로젝트에서 `"approvals": {}`를 아래 항목으로 교체합니다.

```json
"label_approval": {
  "approver_ids": [12345],
  "allowed_files": ["src/item.py"],
  "max_attempts": 2,
  "auto_approve": true,
  "auto_merge": true,
  "merge_method": "merge"
}
```

- `approver_ids`: 신뢰할 수 있는 사람의 숫자 계정 ID입니다. 숫자는 가상 예시입니다. 계정 이름은 바뀌거나 재사용될 수 있어 ID로 확인합니다. 봇과 서비스 계정은 제외하세요.
- `allowed_files`: 변경할 수 있는 파일을 하나씩 적습니다. 테스트·검사 도구·실행 정책 파일은 넣지 마세요.
- `max_attempts`: 최초 구현을 포함한 시도 한도입니다. 1~10입니다.
- **`auto_approve`와 `auto_merge`는 적지 않아도 켜진 것으로 처리합니다.** 사람이 항상 확인할 단계는 `false`로 적으세요.
- `max_children`: Mission 하나가 한 번의 승인으로 만들 수 있는 하위 Issue 수입니다. 1~50입니다. **Mission을 쓸 프로젝트에만 `"max_children": 3`처럼 추가하세요.** 없으면 Mission Issue는 `agent:blocked`가 됩니다.
- `merge_method`: `merge`, `squash`, `rebase` 중 하나입니다. 기본값은 `merge`입니다.

**병합이 곧 배포로 이어지거나, 고정된 검사와 필수 CI가 부족한 저장소는 `auto_merge: false`로 설정하세요.** 자동 병합에서는 구현과 리뷰를 모두 에이전트가 하므로 같은 실수를 놓칠 수 있습니다.

`runner.trigger_label`은 `human:ready`로 두고 프로젝트의 `assignee`와 개별 Issue 승인은 제거합니다. 저장소마다 라벨을 미리 만듭니다.

```bash
repo=<GHES 호스트>/<소유자>/<저장소>
for name in human:ready human:approved human:stop human:mission; do
  gh label create "$name" --repo "$repo" --color 0E8A16
done
for name in waiting planned working verifying needs-review checked done blocked auto-approved auto-merge delegated; do
  gh label create "agent:$name" --repo "$repo" --color 5319E7
done
```

`publish: false`로 먼저 조회하면 다음에 할 일만 보여 주고 아무것도 쓰지 않습니다. 저장소별로 열린 대상 Issue, Issue별 이벤트와 댓글은 각각 1,000건 미만이어야 합니다.

## 진행이 멈췄을 때

`agent:blocked`가 붙으면 이유 댓글이 함께 있습니다. **원인을 해결하고 `agent:blocked`를 떼면** 이어서 진행합니다. 등록된 승인자가 떼면 시도 한도도 새로 시작하고, 다른 사람이 떼면 남은 한도 안에서만 진행합니다.

| 원인 | 할 일 |
| --- | --- |
| Issue 양식이나 허용 파일 오류 | 요청자가 본문을 고칩니다. 그 뒤 승인자가 `human:ready`를 뗐다가 다시 붙이면 에이전트가 승인 여부를 판단합니다. |
| 검사 실패 | 댓글에서 실패한 검사를 확인합니다. 첫 구현에서 실패한 변경은 push하지 않으며, 검사 출력은 러너의 로그 파일에 있습니다. |
| 시도 한도 소진 | 승인자가 범위와 원인을 확인하고 계속할지 정합니다. |
| 같은 단계에서 반복 중단 | 운영자가 러너 로그를 확인합니다. |
| 병합하지 않고 닫은 PR | 닫은 PR은 거절로 보고 멈춥니다. 이어서 하려면 PR을 다시 열고, 처음부터 하려면 작업 브랜치를 삭제한 뒤 라벨을 뗍니다. Mission의 작업 브랜치를 삭제하면 **병합된 하위 결과가 모두 사라지고**, 그 하위 Issue는 닫힌 채로 남습니다. 열린 하위 Issue가 있었다면 그 Issue는 주기마다 `HOLD`가 되고 Mission은 계속 기다리므로, 이어 가려면 그 하위 Issue를 "계획 없음"으로 닫습니다. |
| 충돌이나 허용 범위 밖의 변경 | 담당자가 작업 브랜치를 정리하거나 승인자가 범위를 다시 정합니다. |
| 선행 Issue 문제 | 담당자가 `blocked by` 관계를 고칩니다. |

Mission과 하위 Issue에서는 다음 이유로도 멈춥니다.

| 원인 | 할 일 |
| --- | --- |
| 승인자가 아닌 사람이 `human:mission`을 붙임 | 등록된 승인자가 뗐다가 다시 붙입니다. |
| 프로젝트가 Mission을 허용하지 않음 | 운영자가 `max_children`을 설정합니다. |
| 하위 Issue 한도 초과 | 승인자가 진행 상황을 확인하고, 계속하려면 직접 라벨을 뗍니다. 다른 사람이 떼면 한도가 새로 시작하지 않습니다. |
| 다음 작업을 정하지 못했거나 승인 범위를 벗어난 작업을 제안함 | 댓글의 이유를 보고 Mission 본문의 Scope와 완료 조건을 고칩니다. 본문을 고쳤다면 새 승인도 필요합니다. |
| 하위 Issue를 만들지 못했거나, 만든 하위 Issue 세 개가 목록에 나타나지 않음 | 운영자가 [봇이 라벨을 붙여 Issue를 만들 수 있는지](ghes-runner.md#1-먼저-읽기-전용으로-연결하기) 확인합니다. `agent:delegated` 없이 만들어진 하위 Issue는 닫습니다. 그 뒤 승인자가 라벨을 떼면 다시 시도합니다. |
| Mission 브랜치와 기준 브랜치의 충돌 | 담당자가 `issue-stage/<Mission 번호>` 브랜치에서 충돌을 해결해 push합니다. |
| 하위 Issue가 승인된 내용과 다름 | 바뀐 [제목·본문·라벨](#하위-issue)을 되돌리거나 그 Issue를 "계획 없음"으로 닫습니다. Mission의 Scope를 줄여 생긴 문제라면 Scope를 되돌려도 됩니다. 봇 계정으로 직접 등록한 Issue라면 사람 계정으로 다시 등록합니다. |
| `human:mission`을 뗀 뒤 "러너가 만들지 않은 커밋"으로 멈춤 | Mission을 계속하려면 승인자가 `human:mission`을 다시 붙입니다. |
| 이미 작업 브랜치가 있는 일반 Issue에 `human:mission`을 붙여 같은 이유로 멈춤 | 일반 Issue로 계속하려면 `human:mission`을 뗍니다. Mission으로 새로 시작하려면 작업 브랜치를 삭제합니다. 그 브랜치의 변경은 사라집니다. |

통합 검사가 실패한 Mission에서 `agent:blocked`를 떼면 같은 커밋을 다시 검사합니다. 검사 환경 문제였다면 환경을 고친 뒤 떼면 됩니다.

`human:stop`으로 멈춘 작업을 다시 시작하려면 그 라벨을 뗀 뒤 승인자가 `human:ready`를 뗐다가 다시 붙입니다. 끝난 Issue를 다시 열었을 때도 `human:ready`를 다시 붙여야 합니다. 하위 Issue는 [다른 방법](#중지-변경과-재개)으로 다시 시작합니다.

라벨에 드러나지 않는 상태는 러너의 진행 파일에서 확인합니다. 운영자는 [`status` 명령](ghes-runner.md#4-진행-상황과-로그)을 사용하세요.

| 러너 상태 | 의미 |
| --- | --- |
| `BUSY` | 다른 러너가 이 Issue를 맡고 있습니다. 그 러너가 죽었다면 최대 10분 뒤 이어받습니다. |
| `OVERLAP` | 같은 파일을 고치는 다른 Issue가 진행 중이라 기다립니다. |
| `SETTLING` | CI나 GitHub의 상태 갱신을 기다립니다. |
| `DELEGATED` | Mission이 열린 하위 Issue가 닫히기를 기다립니다. |
| `SUSPENDED` | Mission이 중지됐거나 닫혔거나 유효한 승인이 없어 하위 Issue가 멈춰 있습니다. 단계 라벨이 없을 수 있습니다. Mission의 상태를 먼저 확인하세요. |
| `HOLD` | GitHub나 실행 환경에 오류가 있습니다. 다음 주기에 다시 시도합니다. |

## 기존 라벨에서 전환하기

**라벨의 의미가 바뀌고 자동 승인과 자동 병합이 켜지므로 순서를 지키세요.**

1. 진행 중인 Issue와 PR을 마무리하고 기존 러너를 모두 중지합니다. 새 러너는 기존 상태 디렉터리를 읽지 않습니다.
2. 프로젝트마다 승인자와 `auto_approve`, `auto_merge`를 정하고 `runner.trigger_label`을 `human:ready`로 바꿉니다.
3. 새 라벨을 만듭니다. 라벨 이력이 승인 근거이므로 기존 라벨의 이름을 바꾸지 마세요.
4. 러너를 교체한 뒤 `agent:ready`, `agent:approved`, `agent:stop`을 삭제합니다.

남아 있는 `agent:stop`은 계속 중지로 처리합니다. `agent:ready`나 `agent:approved`만 있는 Issue는 실행하지 않습니다.
