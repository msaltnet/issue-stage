# 병렬 러너 실행 및 검증

## 실행 범위

로컬 파일럿은 **Linux의 Python 3.11+ 표준 라이브러리**로 실행한다. JSON 샘플이나 명시적으로 선택한 공개 GitHub Issue를 읽고 SQLite에 실행 위임, 시도 횟수, 체크포인트와 검증 결과를 저장한다. 스케줄러 한 프로세스가 러너 스레드에 작업을 배정한다. 각 폴링은 가용 슬롯만큼 작업을 선점하고 회차 결과가 기록되면 다음 폴링으로 넘어간다.

모의 엔진은 숫자 샘플 산출물을 한 단계씩 개선한다. 별도 검증 함수가 목표 충족 여부와 직전 체크포인트 대비 개선 여부를 평가한다. 결과의 digest는 샘플 산출물의 SHA-256이다. Git 후보 모드는 커밋·테스트·리뷰 경로를 추가한다. 실제 모델과 사내 인프라 검증은 아래에 기록한다.

## 로컬 재현

저장소 루트에서 다음을 실행한다.

```sh
python3 -m unittest discover -s tests -v

studio_pilot_dir=$(mktemp -d)
cp examples/issues.json "$studio_pilot_dir/issues.json"

studio_pilot() {
    python3 -m studio_runner \
        --issues "$studio_pilot_dir/issues.json" \
        --ledger "$studio_pilot_dir/ledger.sqlite3" "$@"
}

studio_pilot issues
studio_pilot poll --workers 2

for studio_issue_id in 'sample#1' 'sample#2'; do
    studio_revision=$(studio_pilot issues | python3 -c '
import json
import sys
print(next(issue["revision"] for issue in json.load(sys.stdin) if issue["id"] == sys.argv[1]))
' "$studio_issue_id")
    studio_pilot approve "$studio_issue_id" --revision "$studio_revision" --budget 3
done

studio_pilot poll --workers 2 --polls 4 --interval 0.1
studio_pilot status
```

승인 전 폴링의 배정 수는 `0`, 승인 후 네 번의 폴링의 합계는 `5`다. 두 Task가 각각 2회와 3회 실행된 뒤 `needs_review`에 도달해야 한다. `poll --watch --workers 2 --interval 5`로 계속 폴링할 수 있고 Ctrl+C로 종료한다. 실행 중 샘플 Issue 파일을 편집할 때는 별도 파일을 작성한 뒤 동일 디렉터리에서 이름을 바꿔 교체한다.

Ledger는 최초에 사용한 Issue 파일 경로에 연결된다. 폴링 시작 시 파일을 읽을 수 없으면 CLI가 오류로 종료된다. 파일을 복구한 뒤 같은 명령을 다시 실행한다. 보류된 Issue의 요구사항이 동일하면 명시적 재위임으로 남은 예산과 체크포인트를 이어 쓴다. 요구사항이 바뀐 버전을 위임하면 새 체크포인트에서 시작하며 이전 회차의 검증 기록은 남는다.

| 자동 검증 | 확인할 동작 |
| --- | --- |
| 실행 위임 | 위임 전 배정 0건. 오래된 요구사항 버전의 위임 거절 |
| 병렬과 중복 | 서로 다른 두 Issue의 실행이 실제로 겹침. 같은 Ledger의 두 번째 스케줄러는 활성 회차를 선점할 수 없음 |
| 반복 개선 | 독립된 샘플 검사에서 목표에 못 미친 중간 후보는 다음 회차로 넘어감. 목표 도달 시 검토 대기 |
| 중단 후 재개 | 첫 체크포인트 이후 실행 중 프로세스를 종료. 재시작 시 중단 시도를 기록하고 마지막 체크포인트부터 남은 예산으로 재개 |
| 변경 중단 | 요구사항이 바뀌거나 실행 중 Issue가 닫히면 후보를 승격하지 않고 보류 |
| 예산 | 한도를 소진하면 다음 폴링에서 새 회차를 배정하지 않음 |

## 공개 GitHub 재현

`issue-stage` 디렉터리에서 실행한다. 예시 Issue가 닫혔다면 공개 저장소에서 현재 열려 있는 Issue 번호 두 개를 선택한다.

```sh
studio_public_dir=$(mktemp -d)
studio_public() {
    python3 -m studio_runner \
        --github-repo octocat/Hello-World \
        --github-issue 11754 --github-issue 11780 \
        --ledger "$studio_public_dir/ledger.sqlite3" "$@"
}

studio_public issues
studio_public poll --workers 2
for studio_issue_id in 'octocat/hello-world#11754' 'octocat/hello-world#11780'; do
    studio_revision=$(studio_public issues | python3 -c '
import json
import sys
print(next(issue["revision"] for issue in json.load(sys.stdin) if issue["id"] == sys.argv[1]))
' "$studio_issue_id")
    studio_public approve "$studio_issue_id" --revision "$studio_revision" --budget 2
done
studio_public poll --workers 2 --polls 3 --interval 1
studio_public status
```

CLI는 선택한 번호를 `api.github.com`에 비인증 GET으로 요청한다. 제목과 본문 변경을 승인 버전 검증에 사용하고 PR 응답은 거부한다. 공개 모드는 모의 엔진을 사용하므로 각 Issue의 샘플 목표는 2회다. 정상 결과는 승인 전 배정 0건, 승인 후 4건, 마지막 폴링 0건과 두 Task의 `needs_review`다. API 조회가 실패하면 배정 전에 종료한다. 한도 초과가 뜨면 한도가 풀린 후 재실행한다.

**검증 기록** (2026-11-24)

| 경로 | 결과 |
| --- | --- |
| GitHub 연결 도구 → 실제 공개 Issue 응답 → 로컬 러너 | [#11754](https://github.com/octocat/Hello-World/issues/11754)와 [#11780](https://github.com/octocat/Hello-World/issues/11780)의 열린 상태를 실조회했다. 응답을 API 형식으로 변환해 입력한 실행에서 승인 전 배정 0건, 승인 후 회차별 2·2·0건, 두 작업 모두 두 번 실행 후 검토 대기를 확인했다. |
| 러너 CLI → 익명 GitHub REST | 2026-11-25 요청 한도 갱신 직후 #11754와 #11780 직접 조회에 성공했다. 이어진 통합 실행에서는 다시 HTTP 403을 받았다. 모델 검증에는 직접 조회와 승인 revision이 일치하는 연결 도구 응답을 사용했다. |

### 공개 Issue와 실제 CLI 병렬 재작업 검증 (2026-11-25)

GitHub 연결 도구에서 위 두 Issue가 열린 상태임을 다시 확인했다. 읽은 응답을 GitHub 어댑터에 입력하고, 외부망이 없는 네임스페이스에서 OpenCode v2.4.1과 Claude Code 2.1.322를 각각 로컬 모의 API에 연결했다. 각 Issue에 명시적으로 위임한 로컬 샘플 저장소를 배정했다.

| 검증 항목 | 관찰 결과 |
| --- | --- |
| 승인과 병렬 배정 | 승인 전 0건, 승인 후 회차별 2·2·0건. 첫 회차에 두 OpenCode 요청이 실제로 겹쳤다. |
| 테스트와 리뷰 재작업 | 두 작업 모두 첫 Git 후보의 격리 테스트를 통과했다. Claude Code 리뷰 응답이 수정을 요청했고, Ledger를 다시 열어 각 후보와 리뷰 의견으로 두 번째 회차를 실행했다. 두 작업 모두 테스트와 리뷰를 통과했다. |
| 최종 후보 | #11754는 `ef7e870b34a34efeb528c95e8064576326517cb8`, #11780은 `3d5712076dcf656027fa758c5cdb5056bcb797ad`를 `needs_review`로 기록했다. 후보는 임시 샘플 저장소에서 생성했고 원본 샘플 파일 내용은 유지됐다. |

이 실행의 GitHub 입력은 연결 도구에서 가져온 스냅샷이었다. 실제 모델 추론과 사내 Gateway, 원격 Git 쓰기는 검증 범위에 포함되지 않았다.

### 실제 로컬 모델과 프로세스 종료 복구 (2026-11-25)

OpenCode v2.4.1과 Claude Code 2.1.322를 외부망이 없는 네임스페이스에서 실행했다. 검증용 로컬 릴레이는 설치된 Ollama `gemma3:4b`에만 요청을 전달했다. 텍스트 전용 모델이 거부하는 도구 요청 필드는 릴레이에서 제거했다. 모델이 반환한 일반 JSON과 단일 JSON 코드 블록은 같은 스키마로 검증한다. [Ollama OpenAI 호환 API](https://docs.ollama.com/api/openai-compatibility) · [Ollama Claude Code 연결](https://docs.ollama.com/integrations/claude-code)

| 검증 항목 | 관찰 결과 |
| --- | --- |
| 단일 작업 전체 흐름 | 공개 #11754 데이터로 승인한 뒤 OpenCode가 코드 후보를 만들고 격리 테스트 및 Claude Code 리뷰를 통과했다. `404342ab803ab6ad3602208b0af2c7130cc08dd1`을 `needs_review`로 기록했다. |
| 두 작업 중 한 프로세스 종료 | #11754의 OpenCode 프로세스에만 `SIGTERM`을 보냈다. #11754는 `queued`와 `process_interrupted`를 기록했고, #11780은 한 번의 시도로 검토 대기에 도달했다. |
| 재개와 중복 방지 | Ledger를 다시 열고 #11754만 배정했다. #11754는 두 번째 시도에서 `2120b5fca1b324e1dfe1dad634a7001decb9f753`, #11780은 첫 시도에서 `306b648714698e812863912cc0988d65bcf36dfd`를 기록했다. 두 작업 모두 검토 대기였고 후속 폴링은 0건을 배정했다. |
| 검증된 후보 이후의 복구 | 별도 자동 테스트에서 두 Task가 리뷰 재작업 후보를 확보한 다음 한 에이전트 프로세스를 SIGTERM으로 종료했다. 다른 Task는 그대로 완료했고, 종료된 Task만 마지막 테스트 통과 후보와 리뷰 의견을 복원했다. |

로컬 모델을 사용해 유료 API를 호출하지 않았다. 사내 Gateway와 운영 launcher, 다중 호스트 Worker의 장애 복구는 사내 검수 대상으로 남아 있다.

## Git 후보 실행과 두 CLI 검수

비민감 샘플 저장소의 전체 baseline SHA를 고정한다. 아래 예에서 모델 ID, 실행 파일, launcher, 저장소 경로를 승인된 값으로 바꾼다. `files`에는 에이전트가 읽고 교체할 수 있는 기존 추적 UTF-8 파일만 넣는다. `tests`는 후보가 바꿀 수 없는 고정 검증 명령이어야 하며, 고정 테스트 파일과 실행 설정을 `files`에서 제외한다.

```json
{
  "developer": {
    "kind": "opencode",
    "model": "approved-provider/sample",
    "executable": "/opt/studio/bin/opencode",
    "launcher": ["/opt/studio/bin/approved-agent-launcher"],
    "environment": ["STUDIO_LLM_TOKEN"],
    "opencode_config": {}
  },
  "reviewer": {
    "kind": "claude",
    "model": "approved-sample-model",
    "executable": "/opt/studio/bin/claude",
    "launcher": ["/opt/studio/bin/approved-agent-launcher"],
    "environment": ["ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY"]
  },
  "tasks": {
    "sample#1": {
      "repository": "/srv/studio/synthetic-repo",
      "base": "0000000000000000000000000000000000000000",
      "objective": "테스트 기준에 맞게 샘플 값 한 개를 수정한다",
      "files": ["value.txt"],
      "tests": ["/usr/bin/python3", "-m", "unittest", "test_value"]
    }
  }
}
```

OpenCode v2의 승인된 Provider 설정은 `opencode_config.providers`로 공급한다. 자격증명 값은 환경에서 주입한다. launcher는 승인된 Gateway로만 연결되도록 외부 통신을 통제하고, 부모 프로세스가 강제 종료돼도 CLI와 자식 프로세스를 정리해야 한다. CPU·메모리·PID·모델 비용 상한은 운영 환경에서 적용한다. 도구 비활성화 플래그와 테스트의 bubblewrap 격리는 Agent launcher의 정책과 함께 검수한다. 명령을 실행하기 전에 launcher가 승인된 모델에 연결되는지 확인한다.

```sh
studio_git_dir=$(mktemp -d)
studio_git() {
    python3 -m studio_runner --issues examples/issues.json \
        --ledger "$studio_git_dir/ledger.sqlite3" \
        --agent-config /path/to/approved-agent.json \
        --artifacts "$studio_git_dir/artifacts" "$@"
}

studio_git issues
studio_approved_revision=$(studio_git issues | python3 -c '
import json
import sys
print(next(issue["revision"] for issue in json.load(sys.stdin) if issue["id"] == "sample#1"))
')
studio_git approve 'sample#1' --revision "$studio_approved_revision" --budget 3
studio_git poll --workers 2 --polls 3 --interval 1
studio_git status
```

`studio_approved_revision`에는 위 `issues`에서 확인한 전체 revision을 지정한다. 공개 GitHub 모드에서는 `--issues` 대신 `--github-repo`, `--github-issue`를 사용하고 설정의 작업 키도 해당 `owner/repo#번호`로 맞춘다. Issue 본문은 승인 버전 비교에만 사용하며 모델에는 사람이 구성한 `objective`와 허용 파일·리뷰 자료를 전달한다.

`status`에는 후보 Git SHA, 테스트·리뷰 판정과 중단 사유가 남는다. 저장된 `<sha>.bundle`은 고정 baseline 커밋을 전제로 한다. 별도 로컬 검토 저장소에서 baseline을 먼저 확보하고, `git bundle verify <bundle>`로 전제 조건을 확인한 후 후보 브랜치를 가져올 수 있다.

```sh
STUDIO_TEST_BWRAP=1 python3 -m unittest discover -s tests -p test_agent_pipeline.py -v
```

| 검증 경로 | 결과 |
| --- | --- |
| 로컬 Git 및 재작업 | 고정 baseline에서 후보 커밋 생성, Git 정규화 후 커밋 내용 테스트, 리뷰 의견과 테스트 통과 후보로 다음 회차 재개 확인 |
| CLI 프로세스와 테스트 샌드박스 | 두 CLI의 출력 형식을 흉내 낸 별도 프로세스로 진입점부터 검증. 실행 테스트가 후보 파일을 읽고, 후보 마운트는 읽기 전용이며 네트워크 경로가 없는 것을 확인 |
| 실제 OpenCode 및 Claude Code | OpenCode v2.4.1과 Claude Code 2.1.322를 외부망이 없는 네임스페이스에서 실행. 모의 API와 실제 로컬 Ollama로 후보·테스트·리뷰를 확인. 사내 Gateway와 운영 launcher의 강제 종료·egress·비용 상한은 미검증 |

## 사내 검수 항목

승인된 샘플 저장소의 Issue 2건으로 시작한다. 테스트 표에는 환경·버전, 입력 Issue와 후보 SHA, 증거 링크, 통과·실패·미실행을 기록한다.

| 항목 | 검수 시나리오와 통과 기준 |
| --- | --- |
| Issue 읽기 및 버전 | 사내 Git 호스트에서 허용 저장소만 조회한다. 반복 응답이나 페이지가 겹쳐도 Issue별 수정 러너는 하나다. 조회 실패 중에는 신규 작업이 시작되지 않는다. 제목·본문의 요구사항을 바꾸거나 Issue를 닫으면 후속 회차와 원격 쓰기가 보류된다. |
| 다중 Worker와 DB | 사내 FastAPI·PostgreSQL 구성에서 동시 선점 및 갱신 충돌을 시험한다. Worker 강제 종료 후 기존 실행의 종료 또는 권한 회수를 확인하고 재개한다. 오래된 Worker는 완료를 기록하거나 브랜치를 갱신할 수 없다. |
| Agent와 실행 격리 | 승인된 OpenCode 또는 Claude Code와 사내 LLM으로 비민감 샘플을 실행한다. 작업마다 워크스페이스와 세션이 격리되고 파일·네트워크 정책이 강제된다. 취소 시 자식 프로세스도 종료되는지 확인한다. |
| 실제 후보 검증 | 고정 baseline과 동일한 필수 테스트 세트에서 후보를 검증한다. 테스트와 독립 리뷰가 같은 커밋 SHA를 가리킨다. 회귀·같은 실패 반복·예산 소진 시 중단하고 마지막 검증 SHA와 사유를 기록한다. |
| Draft PR | 권한이 부여된 샘플에서 Issue와 후보 SHA를 Draft PR에 연결한다. 쓰기 응답이 끊겨도 원격 상태를 확인한 뒤 재시도해 중복 PR을 방지한다. 병합·배포는 대상 버전별 사람의 승인 대상으로 남긴다. |
| 야간 운영 | 허용 시간대·모델 동시성·용량 지표로 신규 배정을 제한한다. 우선 업무 부하가 늘거나 지표를 잃으면 양보하고, 유효한 위임과 체크포인트로만 재개한다. |

로컬 파일럿의 SQLite Ledger와 프로세스 잠금은 단일 호스트 검증용이다. 프로덕션 DB, 사내 GitHub, 사내 Gateway 모델 호출, 운영 launcher의 네트워크·프로세스 격리 및 용량 제어의 검수 상태는 **미실행**이다.
