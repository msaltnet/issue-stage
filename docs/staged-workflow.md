# 단계별 멀티 에이전트와 사람의 개입

`--workflow` 모드는 하나의 Task에 속한 개별 단계 Run을 러너 풀에 배정한다. 새로운 에이전트 세션은 해당 역할의 지시, 승인된 Issue 초안, 필요한 근거만 받는다. 공개 GitHub나 로컬 JSON을 Issue 입력으로 읽고, Issue 초안은 SQLite에 보존한다. GitHub Issue·PR·라벨 쓰기는 이 흐름의 검수 범위 밖이다.

| 순서 | 단계와 종료 조건 |
| --- | --- |
| 1 | Director가 목적 한 문장을 담은 Issue의 현재 revision을 선택하면 작성 세션이 결과와 확인 방법을 기준별로 초안에 넣는다. 별도 Issue 검토 세션이 필요성, 타당성, 구현 가능성과 검증 방법을 검토한다. |
| 2 | 검토가 통과하면 `needs_approval`에서 Director가 초안과 범위를 확인하고 실행을 위임한다. 구성에 따라 아키텍처·디자인 설계 검토를 병렬로 진행한다. |
| 3 | 수정 러너 하나가 격리된 Git 작업 공간에서 후보 SHA와 번들을 만든다. 고정 테스트와 코드 리뷰 및 선택된 아키텍처·디자인 리뷰가 같은 SHA를 대상으로 실행된다. |
| 4 | 필수 검증이 끝나면 별도 QA 세션이 같은 SHA의 Run을 기준별로 인용해 통과·실패·미검증을 판정한다. 테스트나 리뷰가 실패해도 QA가 해당 결과를 검수표에 연결할 수 있다. 단계 자체가 중단되면 `needs_input`에서 재시도 여부를 확인한다. |
| 5 | Director가 `needs_review`에서 근거를 확인하고 후보를 수락하거나 같은 Task에 재작업을 요청한다. 완료에는 모든 필수 검사와 기준의 통과, 현재 Task 버전과 후보 SHA가 필요하다. 원격 병합·배포 권한은 별도로 받는다. |

재작업으로 새 후보가 생기면 해당 SHA에서 필수 검증을 다시 시작한다. 기존 문자열 형식의 Ledger 초안은 기존 자동 재작업 흐름을 사용하며, 해당 후보의 기록은 `inspect`로 조회한다. 디자인 리뷰는 현재 diff와 구조화된 설명을 기준으로 한다. 화면 캡처 등 별도 시각 자료가 필요한 경우 `needs_input`으로 보낸다.

## 목표 수준과 검증 회차

`start`에 `--min-cycles 3 --max-cycles 10`을 붙이면 **최종 후보 SHA에서 최소 3회 연속으로 고정 테스트·필수 리뷰·QA를 통과**해야 한다. 한 번 통과한 후보에는 같은 SHA의 검증 회차를 추가한다. 어느 회차에서 기준에 미달하면 남은 구현 시도와 검증 예산을 확인한 뒤 새 후보를 만들고, 새 SHA의 통과 횟수는 처음부터 센다.

`--max-cycles`는 실패를 포함해 Task에 배정한 전체 검증 회차의 상한이다. 계획, 구현 자체, 답변 후 같은 검증 단계만 재시도하는 경우는 회차를 추가하지 않는다. 증거가 부족하면 `needs_input`에서 멈추며, 목표를 달성하기 전에 상한에 도달하면 `stopped`와 중단 사유를 기록한다. `--budget`은 별도의 최대 구현 시도 횟수다. 최소·최대 검증 설정은 1~100회이며, 생략 시 최소 1회와 최대 `min(100, 최소 회차 + budget - 1)`을 사용한다.

목표 수준은 승인할 Issue의 완료 기준과 구성의 고정 `tests` 명령에 반영한다. 예를 들어 `p95 ≤ 200ms`를 완료 기준으로 정하고, 고정 테스트가 그 기준을 어길 때 실패하도록 지정할 수 있다. `inspect`의 `verification`에서 `cycles_started`와 현재 SHA의 `passing_cycles`를 확인한다.

## 실행과 사람의 결정

[기존 Git 에이전트 구성](runner-validation.md)을 기준으로 `roles`와 선택적 `reviews`를 추가한다. `roles`의 `issue_write`, `issue_review`, `qa`에는 각각 `developer`·`reviewer`와 같은 구조의 엔진 프로필을 지정한다. `reviews`에서 특정 Issue에 `architecture`, `design`을 지정하면 해당 프로필을 `roles`에 추가한다. 동일한 엔진·모델을 지정해도 역할마다 새 세션이 열린다.

```json
{
  "roles": {
    "issue_write": {"kind": "claude", "model": "approved-model", "launcher": ["/opt/studio/bin/approved-agent-launcher"]},
    "issue_review": {"kind": "claude", "model": "approved-model", "launcher": ["/opt/studio/bin/approved-agent-launcher"]},
    "qa": {"kind": "claude", "model": "approved-model", "launcher": ["/opt/studio/bin/approved-agent-launcher"]}
  },
  "reviews": {}
}
```

다음 예는 `issue-stage`에서 실행한다. `studio_issue_revision`은 `issues`가 반환한 revision, `studio_task_id`는 `start`가 반환한 ID, `studio_decision_version`은 판단하기 직전에 본 `inspect`의 version으로 설정한다.

```sh
studio_workflow() {
    python3 -m studio_runner --workflow --issues examples/issues.json \
        --ledger /path/to/workflow.sqlite3 --agent-config /path/to/workflow-config.json \
        --artifacts /path/to/git-artifacts "$@"
}

studio_workflow issues
studio_workflow start 'sample#1' --revision "$studio_issue_revision" \
    --budget 5 --min-cycles 3 --max-cycles 10
studio_workflow poll --watch --workers 2 --interval 5
```

스케줄러가 실행되는 동안 같은 구성으로 다른 터미널에서 대기열을 다룬다.

```sh
studio_workflow inbox
studio_workflow inspect "$studio_task_id"
studio_workflow respond "$studio_task_id" --version "$studio_decision_version" approve
```

| 상태 | 결정 |
| --- | --- |
| `needs_approval` | `approve`로 실행 위임, `revise --message '수정 요청'`으로 Issue 초안 재작성 |
| `needs_input` | `answer --message '답변'`으로 질문한 단계만 재배정. 이미 끝난 동료 리뷰는 유지 |
| `needs_review` | `complete`로 후보 SHA 검토 완료, `revise --message '수정 요청'`으로 재작업 |
| `needs_input` 또는 `needs_review`에서 요구사항 변경 | `refine --message '변경할 요구사항'`으로 Issue 작성·검토에 돌아감. 이전 위임을 해제하고 새 초안에 대한 위임을 받음 |
| 진행·대기 중 | `pause <id> --version <version>`, `resume`, `cancel`로 해당 Task 제어 |

### 후보와 기준별 근거 조회

로컬 샘플은 구성에서 실행 범위를 지정한 Issue의 `title`에 “빈 검색어를 입력하면 안내를 표시한다”처럼 목적 한 문장을 넣어 시작한다. `inspect`에서 `criteria`의 기준 ID, 기대 결과, 확인 방법과 `scope`의 저장소·기준 커밋·수정 가능 파일을 확인한다. 초안 수정이 필요하면 `revise`로 의견을 남기고 새 초안을 검토한 뒤 `approve`한다. 확인 방법은 검수에 쓰이며, 고정 테스트는 운영자가 승인한 구성에서 실행한다.

```sh
studio_workflow review "$studio_task_id" --sha "$studio_candidate_sha" --criterion C1 --diff
studio_workflow respond "$studio_task_id" --version "$studio_decision_version" revise \
    --sha "$studio_candidate_sha" --criterion C1 --message '공백만 입력한 경우도 확인해 주세요.'
studio_workflow review "$studio_task_id" --sha "$studio_new_candidate_sha"
studio_workflow respond "$studio_task_id" --version "$studio_new_decision_version" complete \
    --sha "$studio_new_candidate_sha"
```

`review`는 조회한 SHA의 최신 검증 회차, 위임한 초안 해시, 기준별 QA 설명과 연결된 Run을 보여준다. `--criterion`으로 기준 하나를 열어도 전체 필수 검사 결과를 함께 볼 수 있다. 고정 테스트 근거에는 결과를 남기고 구성의 명령 인자와 원본 표준출력은 저장하지 않는다. `--diff`는 로컬 Git 번들이 남아 있을 때 변경 내용을 함께 연다. 이전 SHA는 조회할 수 있으며 `current: false`로 표시한다. 결정에 쓰는 버전은 현재 후보의 검수표에서 읽는다. 동일 SHA의 이전 회차 Run은 `inspect`에 남는다.

이미 시작한 에이전트 호출은 launcher의 제한 시간까지 종료될 수 있다. 일시정지 중에는 후속 단계를 배정하지 않으며, 취소 이후 도착한 결과는 반영하지 않는다. 읽기 전용 조회와 사람의 결정은 실행 중에도 가능하다. Issue 변경 또는 종료는 기존 작업을 `stale`로 전환하며, 변경된 요건은 새 revision을 선택해 다시 검토한다.

Ledger에는 Task 상태와 단계 Run, 후보 SHA, Issue 초안과 명확화 답변을 묶은 해시, 사람의 결정이 남는다. 변경 전 조회에서 본 `version`을 제출해야 하며, 동시에 들어온 오래된 결정은 거절된다. 스케줄러가 중단돼 완료를 기록하지 못한 단계는 재기동 시 사람에게 재시도를 확인한다. 로컬 파일럿은 단일 호스트와 배치 폴링을 사용한다.

## 검증

`python3 -m unittest discover -s tests -v`로 병렬 리뷰, 사람 입력 대기 동안 다른 Task의 진척, 버전이 지난 결정 거절, 재작업 후 리뷰·QA의 SHA 일치, 취소 시 늦게 도착한 결과 폐기를 검증한다. Linux 네임스페이스가 지원되면 `STUDIO_TEST_BWRAP=1`을 지정해 모의 에이전트 프로세스와 Git 후보를 사용하는 CLI 종단 간 검증도 실행한다.

CLI 종단 간 검증에서는 로컬 초안 작성과 검토, 승인, Git 후보 생성, 격리 테스트, 리뷰, 기준별 QA, 최종 완료를 확인했다.

### P0 로컬 기준선과 P1a 검증 (2026-12-10)

- 변경 전 Studio 단위·통합 48개 중 47개가 통과했다. Linux 네임스페이스 종단 간 테스트 1개는 실행 조건에서 제외됐다.
- “빈 검색어에서 안내 표시” 샘플의 P0 모의 실행에서는 초안 수정, 위임, 최종 수락을 한 번씩 입력했다. QA는 미검증 0건을 보고했지만 기준별 방법과 Run 참조를 기록할 수 없었다. 검수 조회부터 수락까지의 스크립트 시간은 약 11ms였다. 사람의 검수 시간은 측정하지 않았다.
- 같은 목적의 P1a 모의 실행에서는 초안을 수정·승인한 뒤 첫 후보의 실패 근거를 열어 C1 재작업을 요청했다. 이전 버전과 이전 SHA의 수락을 각각 거절했고, 새 후보는 정확한 버전과 SHA로 수락했다. 별도 CLI 통합 테스트에서 로컬 Git 번들과 diff를 확인했다. 이 결과는 사내 환경 및 실제 모델 검증과 별개다.

### 실제 로컬 모델 검증 (2026-11-27)

이전 실행의 반복 반려를 재현한 뒤 리뷰 입력에서 이전 에이전트 판정을 제외했다. 작성·구현 세션은 수정 의견을 받고, 재검토 세션은 새 초안과 사람의 명확화 답변을 받는다. 구현 프롬프트는 기존 파일을 `current_files`로 전달하고, QA는 승인된 완료 기준을 `C1`, `C2` 같은 ID로 판정한다. Ledger에는 ID에 대응하는 원래 기준과 결과를 기록한다.

- OpenCode v2.4.1과 Claude Code 2.1.322를 외부망이 없는 환경에서 Ollama `gemma3:4b`에 연결했다. Claude Code가 Issue 작성·검토와 코드 리뷰를, OpenCode가 구현과 QA를 맡았다.
- 첫 구현 응답의 형식 오류로 `needs_input`에 멈췄다. 검증용 답변을 기록한 뒤 구현 단계만 재개했다. 후보 `20df022206097fb2dd64ef43ec2d7d1d60bf9c9c`의 고정 테스트와 코드 리뷰가 통과했고, QA가 완료 기준 3개를 통과로 기록했다. 완료 결정을 기록해 `done`에 도달했다.
- QA 응답 형식은 검증용 로컬 릴레이가 Ollama의 `response_format` JSON 스키마로 제한했다. 스키마는 기준 ID와 허용 상태를 지정했으며 판정은 모델이 수행했고 러너가 다시 검증했다. 같은 모델의 프롬프트 기반 QA에서는 입력을 반복하는 응답이 나와 `needs_input`에 멈추는 것도 확인했다. [Ollama 구조화 출력](https://docs.ollama.com/capabilities/structured-outputs)

이 검증에는 로컬 샘플 Issue와 임시 저장소를 사용했다. 실제 모델의 선택적 아키텍처·디자인 리뷰와 사내 Gateway 연동은 추가 검수 대상이다.
