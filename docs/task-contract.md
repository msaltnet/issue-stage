# Task / Run / Approval Contract

> 2026-11-23 · 설계 초안

한 Task는 검증 가능한 하나의 결과를 의미한다. Run은 그 작업을 수행한 **개별 실행 시도**다. Task와 Run의 상태 및 권한을 혼동하지 않는다.

## Task 계약 예시 (실행 가능한 설정이 아닌 표본)

~~~yaml
task:
  id: TASK-001
  project: sample-project
  objective: "허용된 모듈의 입력 검증 오류 수정"
  execution_mode: manual-approved
  priority: normal
  scope:
    repo: "approved/sample-repo"
    base_ref: "main"
    allowed_paths: ["src/validation/**", "tests/validation/**"]
    prohibited_actions: ["deploy", "merge", "network-write"]
  done_gate:
    - "변경 범위 이탈 없음"
    - "단위 테스트 통과"
    - "독립 Reviewer 결과 첨부"
    - "정확한 commit SHA를 사람에게 제시"
  budget:
    max_attempts: 2
    max_duration_seconds: 1800
    max_parallel_runs: 1
~~~

## 실행 전 Gate

- Task가 사람에게 채택되고 **해당 범위의 실행 위임**을 받았는가?
- Repo·Branch·allowed_paths가 프로젝트 허용 목록에 있는가?
- 현재 HEAD와 승인된 입력 버전이 일치하는가?
- 사용 가능 Engine/모델/도구 및 모델별 할당량이 충족되는가?
- 다른 Run이 동일 경로를 변경하고 있지 않은가?
- 격리 Worktree/Container와 Run lease를 생성했는가?

### GitHub Issue와 실행 위임

- Issue에서 작업 목적·범위·완료 기준을 읽고, Director가 위임한 해당 내용의 스냅샷을 Task에 연결한다. Issue의 라벨과 일반 댓글은 작업 현황으로 취급한다.
- 배정과 다음 개선 회차를 시작하기 전에 현재 Issue가 열려 있고 승인된 요구사항이 유지되는지 확인한다. Issue가 닫히거나 요구사항이 바뀌면 다음 회차와 원격 쓰기를 보류한다. 변경된 요구사항으로 진행하려면 다시 위임받는다.
- PR은 Issue와 연결하고 동일한 후보 SHA의 테스트·리뷰 근거를 남긴다. Issue 종료나 PR 상태 변경으로 Task를 자동 완료하거나 병합·배포 권한을 부여하지 않는다.

## 실행/검증 후 Gate

- Runtime 프로세스 및 자식 프로세스의 종료가 확인됐는가?
- 변경 파일 allowlist, 테스트 결과, diff/SHA가 증거로 남았는가?
- 별도 Reviewer와 Verifier가 결과를 확인했는가?
- PR 생성 권한이 있는 경우에만 검토용 PR을 만들었는가?
- 성공/실패/취소/보류 사유와 재시도 가능 여부를 기록했는가?

## 승인 규약

Approval = actor + action + project + target_ref + target_digest + scope + granted_at + expires_at.

- **실행 승인**은 Agent가 특정 Task를 수행할 권리다.
- **PR 생성 승인**은 해당 Repo/branch에 Review용 PR을 만들 권리다.
- **병합 승인**은 현재 HEAD·테스트·리뷰가 일치하는 정확한 PR 버전의 단회 권리다.
- **배포 승인**은 환경/Artifact 버전이 정확히 명시된 별도 권리다.

Task Done이나 Run Succeeded는 **새로운 병합/배포/후속 작업 권한을 생성하지 않는다**. 대상 SHA가 변경되면 승인 유효성을 재검토한다.

## 오류 복구

| 원인 | 대응 |
| --- | --- |
| 모델 timeout/일시 오류 | 예산 범위 안에서 제한적 재시도 |
| 테스트 실패 | 실패 증거와 수정 제안 |
| 정책 위반/외부 전송 시도 | 즉시 중단, 자동 재시도 금지 |
| Worker 충돌/종료 | lease 및 외부 쓰기 상태 readback 후 복구 판단 |
| PR 쓰기 결과 불명 | 대상 조회로 중복 여부 확인 |
| 원본 HEAD 변경 | 재검토 및 필요 시 재승인 |

승인되지 않은 Task 실행은 기본 거부하고, 모든 상태 전이를 AuditEvent로 남긴다.


## Night Plan과 QualityCycle 실행 권한

Night Shift는 **기존에 사람이 선택하고 위임한 Task의 승인된 범위**를 반복 수행하는 실행 모드다. 야간이라는 시간 조건은 별도 권한을 생성하지 않는다.

- NightPlan은 승인된 Task ID, 유효 윈도우/시간대, 모델/GPU/Run 예산, 일시중지 정책을 저장한다.
- QualityCycle은 같은 Task 안의 **구현 → 테스트 → 독립 검토 → 개선 판단** 단위다. 새 Cycle은 기존 Scope·Done Gate·승인 유효성·예산을 다시 확인한다.
- QualityCycle은 고정 baseline과 최신 후보 SHA, 개선 근거, 다음 단계, 자동 중단 사유를 기록한다.
- 현재 모델이나 Agent가 '더 개선할 수 있다'는 이유만으로 Task/Repo/권한을 변경하거나 다음 작업을 생성할 수 없다.
- Stop 조건: 목표 달성, 정책 위반, 회귀, 반복 정체, 실행 제한 소진, 원본 버전 변경, 사내 LLM 용량 부족.
- 일시중지 후에는 Checkpoint와 외부 쓰기 상태를 readback한 뒤 이어간다. 새로 생성한 PR이나 commit은 중복으로 쓰지 않는다.
- 야간 Run이 생성한 최종 후보는 **Needs Review**이고, 병합/배포는 별도 승인이다.

자세한 설계는 [Night Shift](autonomous-night-shift.md) 및 [Quality Loop](quality-improvement-loop.md) 참고.
