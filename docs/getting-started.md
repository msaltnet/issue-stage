# Issue Stage 시작하기

Issue Stage는 작업 요청을 Issue로 받고, 변경 결과를 Pull Request(PR)로 전달합니다. **먼저 로컬 데모로 결과를 읽는 법을 익힌 다음, 사내 저장소에서는 읽기 전용으로 연결을 확인하세요.** 두 환경의 상태 디렉터리와 명령은 서로 다릅니다.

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

프로젝트에서 [라벨 승인 모드](label-approval.md)를 사용하면 아래의 Issue별 설정 등록을 생략합니다. 라벨 모드 전용 양식과 승인 순서를 따르세요.

예를 들어 사내 저장소에서 목록이 비었을 때 오류가 나는 문제를 해결한다고 가정합니다. 아래 이름과 번호는 예시입니다.

### 요청자 — 작업을 작게 정의하기

대상 저장소에 다음과 같이 Issue를 만들고 `agent:ready` 라벨을 붙입니다.

> - **제목** 빈 목록의 항목 수 계산 오류 수정
> - **목표** 빈 목록을 전달하면 예외 없이 0을 반환합니다.
> - **허용 파일** `src/item.py`
> - **AC-1** 빈 목록이면 0, 항목 두 개면 2를 반환합니다.
> - **제외 범위** 공개 함수의 인자, 의존성, 테스트 및 CI 설정은 변경하지 않습니다.

완료 조건(AC)은 검사로 재현할 수 있게 작성합니다. 기존 프로젝트에 그 조건을 검사하는 테스트가 있는지 확인하세요. 더 자세한 예시는 [Issue 양식](../templates/issue.md)을 참고하세요.

### 운영자 — 발견한 작업과 승인한 작업 구별하기

[GHES 설치 가이드](ghes-runner.md)에 따라 설정 파일과 인증 정보를 준비합니다. `runner.publish`는 `false`로 두고 아래 명령을 실행합니다.

```bash
python3 -m issue_stage.runner once --config deploy/ghes/config/runner.json --state-dir .runner-state
python3 -m issue_stage.runner status --state-dir .runner-state
```

1. `projects[].repo`에서 대상 저장소를 찾습니다. `results[]`의 `OBSERVED`는 라벨로 찾은 후보입니다. Issue 번호와 제목·본문을 직접 확인합니다.
2. 운영자가 승인한 경우에만 해당 프로젝트의 `approvals`에 번호를 문자열 키로 추가합니다. `results[].revision`을 `revision`에, `projects[].base`를 `base_sha`에 기록합니다. 이 예제에서는 `files`에 `src/item.py`만 넣고 `acceptance`에 AC-1을 명시합니다. 필수 항목인 `max_attempts`에는 승인한 최대 시도 횟수(1~10)를 입력합니다.
3. 같은 명령으로 다시 조회해 `DRY_RUN`을 확인합니다. 이 단계는 승인 입력과 원격 상태를 대조합니다. 모델이나 검사 명령을 실행하지 않습니다.
4. 전용 Docker 환경과 모델 접근 정책, 검사 명령, 리뷰어를 확인한 뒤에만 게시 모드를 켭니다. 설정을 바꾸기 전 실행 중인 러너를 먼저 중지합니다.

예를 들어 Issue 7번에 두 번의 시도를 승인했다면 해당 프로젝트의 `"approvals": {}`에서 빈 객체를 아래 객체로 교체합니다. 두 해시는 형식 예시이므로 반드시 직접 확인한 값으로 바꾸세요.

```json
{
  "7": {
    "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "base_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "files": ["src/item.py"],
    "acceptance": "AC-1: 빈 목록이면 0, 항목 두 개면 2를 반환합니다.",
    "max_attempts": 2
  }
}
```

### 운영자 — 실행하고 상태 확인하기

호스트에서 직접 운영할 때 아래 명령을 씁니다. [Docker Compose 방식](ghes-runner.md)을 택했다면 같은 프로젝트에 호스트 러너를 추가로 띄우지 마세요.

```bash
python3 -m issue_stage.runner start --config deploy/ghes/config/runner.json --state-dir .runner-state
```

`start`는 터미널에서 계속 실행됩니다. `once`는 한 주기만 진행하므로 한 번의 호출로 PR 게시와 리뷰가 모두 끝나지는 않습니다. 다른 터미널에서 같은 저장소 루트와 상태 경로를 사용하세요.

```bash
python3 -m issue_stage.runner status --state-dir .runner-state
python3 -m issue_stage.runner stop --state-dir .runner-state
```

중지 후에는 기존 프로세스가 종료됐는지 확인합니다. `resume`은 중지 표시만 해제합니다. 계속하려면 위의 `start`를 다시 실행하세요.

```bash
python3 -m issue_stage.runner resume --state-dir .runner-state
```

### 리뷰어 — PR에서 확인하기

- 작업 브랜치는 `issue-stage/7`처럼 Issue 번호로 구분합니다. Draft PR에서 허용 파일만 바뀌었는지 확인하고 Issue 댓글의 후보 SHA를 PR의 최신 커밋과 비교합니다.
- 수정이 필요하면 지정된 리뷰어가 현재 커밋에 **Changes requested** 리뷰를 제출합니다. 일반 댓글만으로는 재작업을 시작하지 않습니다.
- **Approved** 리뷰 후에는 러너가 같은 커밋에서 세 검사를 다시 실행합니다. `issue-stage/local` 상태와 Issue 댓글을 확인합니다.
- 최종 병합 담당자는 [검증 기준](quality-gates.md)에 따라 현재 SHA, 독립 리뷰, AC와 필수 검사를 확인합니다. 중간에 커밋이 바뀌었다면 이전 승인을 재사용하지 않습니다.

## 3. 진행이 멈췄을 때

| 상황 | 먼저 확인할 것 |
| --- | --- |
| 첫 조회 후 Issue가 보이지 않음 | 검색 결과는 변경분 위주입니다. 대상 저장소·열린 상태·라벨을 확인하세요. 승인한 번호는 매 주기 다시 조회합니다. |
| `OUTSIDE_WINDOW` | 설정한 시간대와 시작·종료 시각을 확인합니다. |
| `FAILED` / `BUDGET` | 검사 결과나 시도 한도를 검토합니다. 기존 승인을 임의로 확대하지 않습니다. |
| `HOLD` | 승인 당시 본문·기준 SHA, 작업 브랜치, 리뷰, 원격 쓰기 결과와 남은 컨테이너를 대조합니다. 상태 파일을 삭제해 재시도하지 마세요. |
| `CHECKED`인데 병합이 안 됨 | 정상입니다. 최종 승인을 받은 사람이 병합합니다. |

공개 저장소용 `python3 -m issue_stage.queue`는 **사내 GHES를 조회하지 않습니다**. 사내에서는 러너의 `status`와 대상 저장소의 Issue·PR을 함께 확인합니다.

## 4. 수동 운영과 여러 Issue가 필요한 경우

러너 없이도 [Issue 양식](../templates/issue.md)으로 목표와 범위를 승인한 후 변경을 Draft PR로 제출할 수 있습니다. 독립 리뷰와 UT·E2E·Docs의 결과 및 링크를 [PR 양식](../templates/pr.md)에 기록하고 [실행 요약](../templates/run-report.md)을 남깁니다. 실제 승인과 병합을 확인한 뒤에만 Done으로 표시합니다.

설계부터 필요한 큰 과제는 [Mission 양식](../templates/mission.md)으로 시작합니다. 현재는 사람이 다음 절차를 관리합니다.

1. 요구사항과 기술 설계, 테스트·통합 방법, 하위 Issue 간 의존성을 설계 PR에 기록합니다.
2. 독립 검토 후 책임자가 설계 버전을 승인하면 하위 Issue를 등록합니다. 선행 작업이 병합되지 않았다면 명시적으로 승인된 격리 통합 방식이 있을 때만 후속 작업을 진행합니다.
3. 하위 작업을 마친 뒤 통합 SHA에서 전체 완료 조건과 검사를 다시 확인합니다. [Mission 보고서](../templates/mission-report.md)에 근거를 남기고 최종 승인을 받습니다.

[Mission 계약](mission-mode.md) · [보안 기준](security.md) · [로드맵](roadmap.md)
