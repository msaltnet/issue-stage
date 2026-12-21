# M2 실행 파일럿 가이드

Issue 한 건을 승인한 뒤 후보 커밋을 만들고 검사한다. 실행 결과는 Draft PR과 Issue 실행 요약에 같은 Run ID, Issue 리비전, 후보 SHA를 남긴다. 이 가이드는 공개 저장소에서 재현하는 모의 실행과 대상 Git·CI에서 확인할 항목을 설명한다.

## 1. 공개 Issue Stage 저장소에서 재현

Linux 또는 macOS에서 Git 2.34 이상과 Python 3.11 이상이 필요하다. `msaltnet/issue-stage`를 클론하고 M2 코드가 포함된 커밋을 체크아웃한 뒤 저장소 루트에서 실행한다.

~~~sh
issue_stage_state=$(mktemp -d)
python3 -B -m issue_stage simulate fixtures/m2-scenario.json \
  --state-dir "$issue_stage_state"
python3 -B -m issue_stage simulate fixtures/m2-scenario.json \
  --state-dir "$issue_stage_state"
python3 -B -m unittest discover -s tests -v
~~~

샘플은 `example/canopy#1`의 승인 리비전 `canopy-1-r1`을 사용한다. M1 계획에서 구현 후보를 고른 뒤 임시 Git 저장소에서 고정된 샘플 변경을 커밋하고 검사한다. stdout의 `provenance`는 `offline-simulation`이다. 실행 요약과 Draft PR 기록은 상태 디렉터리의 `state.json`에 저장된다. 같은 명령을 두 번 실행해도 요약과 Draft PR은 각각 한 건이다.

프로세스 중단 후에는 [M4 복구 가이드](m4-recovery.md)에 따라 같은 상태 디렉터리에서 재시도한다.

- 모의 입력과 기록은 공개 가능한 가상 데이터다. 비공개 Issue·코드·로그와 자격증명은 프로젝트에서 승인한 경계에 보관한다.
- 모의 Git 커밋 SHA는 로컬에서 만든 실제 Git 객체의 SHA다. M1 입력에 들어 있는 가상 저장소의 기준 SHA와는 별개다.
- `--snapshot`과 `--allowlist`로 다른 가상 입력을 지정할 수 있다. `--readback`을 사용하면 게시 직전의 별도 스냅샷을 공급해 리비전 또는 HEAD가 바뀐 상황을 재현할 수 있다.

| 확인 | 기대 결과 |
| --- | --- |
| 최초 실행 | 고정 검사가 통과하고 동일한 후보 SHA로 모의 Draft PR과 실행 요약이 기록된다. |
| 같은 Run ID, 같은 입력 재시도 | 기존 결과를 돌려주며 Draft PR과 실행 요약 수는 유지된다. |
| 고정 검사 실패 | 실패한 검사의 후보 SHA가 실행 요약에 남고 Draft PR 생성이나 갱신은 보류된다. |
| 게시 직전 승인 리비전이나 PR HEAD 변경 | 게시가 중단되고 이전 상태가 보존된다. |

CLI 종료 코드는 성공 0, 고정 검사 실패 1, 입력 오류나 게시 중단 2다. 실패 경로를 재현하려면 샘플 시나리오를 복사한 뒤 `agent_result`를 `fail`로 바꾸고 새 상태 디렉터리에서 실행한다. 시나리오를 다른 디렉터리에 두면 원래 가상 입력과 허용 목록을 `--snapshot`, `--allowlist`로 지정한다.

공개 저장소의 [Issue Stage simulation 워크플로](../.github/workflows/simulation.yml)는 PR에서 같은 테스트와 모의 실행을 수행한다. 표준 GitHub 호스팅 러너를 사용하며 판정 결과는 Job 로그에서 확인할 수 있다.

성공 실행의 로컬 커밋은 `state.json`의 Git bundle로 확인할 수 있다. Bundle의 HEAD가 실행 요약의 `candidate_sha` 및 모의 Draft PR의 `head`와 일치하는지 확인한다.

~~~sh
python3 -B - "$issue_stage_state" <<'PYTHON'
import base64
import json
from pathlib import Path
import sys

state_dir = Path(sys.argv[1])
state = json.loads((state_dir / "state.json").read_text())
run = state["run_summaries"]["m2-canopy-1"]
(state_dir / "candidate.bundle").write_bytes(base64.b64decode(run["candidate_bundle_base64"]))
print(run["candidate_sha"])
PYTHON
git bundle list-heads "$issue_stage_state/candidate.bundle"
~~~

### 로컬 모델로 같은 샘플 검증

운영자가 관리하는 실행 파일을 연결하면 같은 샘플에서 모델이 제안한 JSON을 실제 Git 후보에 반영해 고정 검사로 확인할 수 있다.

~~~sh
python3 -B -m issue_stage pilot fixtures/m2-scenario.json \
  --launcher /absolute/path/to/approved-model-launcher > model-pilot.json
~~~

실행 파일은 표준 입력으로 비민감 카탈로그와 변경 요청을 받고, 표준 출력으로 수정한 JSON 객체 하나를 반환한다. 실행 파일의 작업 디렉터리와 홈은 임시 디렉터리다. 승인된 제공자 연결과 프로세스·네트워크 격리는 실행 환경에서 적용한다. 샘플 파일 경로, Git 명령, 판정 기준은 러너가 고정한다. 시나리오의 `agent_result`는 모의 실행에만 적용된다.

아래는 승인된 로컬 Ollama에 `gemma3:4b`가 설치되어 있을 때 사용할 수 있는 실행 파일 예시다. [Ollama Generate API](https://docs.ollama.com/api/generate)

~~~python
#!/usr/bin/python3
import json
import sys
import urllib.request

request = urllib.request.Request(
    "http://127.0.0.1:11434/api/generate",
    data=json.dumps({
        "model": "gemma3:4b",
        "prompt": sys.stdin.read(),
        "stream": False,
        "format": "json",
        "options": {"temperature": 0, "num_predict": 96},
    }).encode(),
    headers={"Content-Type": "application/json"},
)
client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with client.open(request, timeout=55) as response:
    print(json.load(response)["response"])
~~~

결과는 `local-model-pilot`로 표시하며 Run ID, 승인 리비전, 후보 SHA와 검사 판정을 담는다. 고정 검사와 리비전·HEAD 재조회가 통과하면 `candidate_bundle_base64`를 제공한다. 종료 코드 1은 후보 검사 실패, 2는 입력·실행 오류 또는 재조회 중단을 뜻한다. 결과는 표준 출력으로 전달하고, 원격 게시에는 대상 환경의 별도 승인과 검증이 필요하다.

2026-12-17 로컬 검증에서 OpenCode v2.4.1을 별도 파일·네트워크 네임스페이스에서 실행하고 Ollama의 `qwen3:14b`에만 연결했다. `m2-canopy-1`의 고정 검사가 통과했고, 번들을 다시 열어 후보 `b9ef8fb2e405395969ecea83752e290a0473a3cb`와 카탈로그 내용을 확인했다. 위 예시의 `gemma3:4b`는 Ollama API를 직접 호출하는 경로에서 통과했다.

## 2. 대상 Git·CI 환경 준비

공개 GitHub로 실증한다면 쓰기 범위를 승인받은 **전용 공개 샘플 저장소**와 비민감 샘플 파일을 사용한다. GitHub Actions에서 공개 시험을 할 때는 GitHub 호스팅 러너를 사용한다. 공개 샘플의 러너와 자격증명은 샘플 저장소에만 접근하도록 격리한다. [GitHub Actions 보안 가이드](https://docs.github.com/en/actions/reference/security/secure-use)

대상에 맞게 승인된 Git 호스트, 격리 CI 러너와 모델 제공자를 선택한다. 관리형 서비스와 자체 호스팅 환경에 같은 승인·범위·SHA 확인 절차를 적용한다. 운영자는 다음 항목을 정한다.

| 항목 | 정할 값 |
| --- | --- |
| 대상 | 저장소 하나, 보호할 기준 브랜치, 쓰기가 허용된 작업 브랜치, 샘플 Issue 번호 |
| 승인 | Director, 승인된 Issue 리비전, Objective·AC·허용 경로·시간·시도 한도 |
| 실행 | 수동으로 승인한 CI Run, 한 Issue당 쓰기 실행 한 개, 실행 시간제한 |
| 에이전트 | 모의·가상 데이터 실증은 고정 변경기. 실제 에이전트 실증은 대상 환경에서 승인한 OpenCode 프로필 |
| 검증 | 후보가 수정할 수 없는 고정 검사, AC별 기대 결과, 로그·아티팩트 보존 위치 |
| 쓰기 권한 | 작업 브랜치 갱신, Draft PR 생성, 해당 Issue의 실행 요약 쓰기 |

GitHub Actions의 `GITHUB_TOKEN`으로 게시한다면 게시 Job에만 필요한 권한을 부여한다. 작업 브랜치 갱신에는 `contents: write`, Draft PR 생성에는 `pull-requests: write`, Issue 댓글에는 `issues: write`가 필요하다. 저장소의 PR 생성 설정과 상위 조직 정책도 확인한다. 포크 PR의 코드나 본문을 쓰기 토큰이 있는 Job에서 실행하지 않는다. [워크플로 권한](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax) · [저장소 Actions 설정](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository)

## 3. 승인된 샘플 Issue 한 건 실증

1. [Issue 템플릿](../templates/issue.md)에 한 파일을 바꾸는 목표와 AC를 적는다. Director가 대상 리비전, 수정 허용 경로, 예산을 승인한다.
2. 쓰기 자격증명 없이 기준 SHA를 체크아웃한다. Issue 리비전, 승인, 기존 Draft PR과 HEAD, 활성 실행을 확인한다. 바뀌거나 불명확한 값이 있으면 시작을 보류한다.
3. 승인된 경로에만 샘플 변경을 적용하고 후보 커밋을 만든다. 후보 SHA에서 고정 검사를 실행한다. 검사 실패 시 해당 SHA와 실패 근거를 기록하고 작업 브랜치와 Draft PR HEAD를 유지한다.
4. 게시 Job에서 Issue 승인 리비전, 기준 브랜치 SHA, 작업 브랜치의 현재 ref(또는 부재), 연결된 Draft PR과 HEAD를 다시 읽는다. 모두 실행 시작 때의 관찰과 일치하고 검사가 통과한 경우에만 게시한다. 작업 브랜치가 이미 있다면 후보는 그 커밋의 후손이어야 한다. 원격 작업 ref가 예상 값일 때만 갱신하는 조건부 쓰기를 사용한다. 조건부 갱신이 실패하거나 게시 후 다시 읽은 기준 SHA가 바뀌었으면 후속 쓰기를 중단하고 현재 상태를 기록한다.
5. 게시를 재시도하기 전에 저장소·base·head·연결 Issue로 기존 Draft PR을 찾고, Issue 댓글에서 같은 Run ID를 조회한다. 같은 후보 SHA의 기록은 재사용한다. 응답을 잃었거나 상태가 여러 건으로 갈리면 실제 반영을 확인할 때까지 쓰기를 중단한다.
6. [Run Summary 템플릿](../templates/run-report.md)의 Run ID, 승인 리비전, 전후 PR HEAD, 검사와 CI 링크를 기록한다. 같은 Run ID로 한 번 더 실행해 Draft PR과 댓글이 중복되지 않는지 확인한다. PR은 Draft로 두고 사람의 검토를 받는다.

## 완료 판정

모의 실행은 코드와 계약의 재현 근거다. 실제 환경 검증은 대상 저장소에서 **Draft PR 한 건**, 그 HEAD와 일치하는 CI 검사 근거, 같은 Run ID를 가진 Issue 실행 요약을 확인했을 때 기록한다. 검사 실패, 중복 실행, 리비전 또는 HEAD 변경 시 쓰기가 진행되지 않는 것도 샘플에서 확인한다. M3의 독립 리뷰, UT·E2E·Docs 병렬 검증, 배포는 이 파일럿 범위 밖이다.

## 공개 GitHub 실증 기록

전용 공개 샘플 저장소에서 GitHub Actions가 고정 변경과 검사를 수행했다. 운영자가 CI에서 생성된 후보 `16f3c52`를 검증한 뒤 Draft PR과 Issue 실행 요약을 한 건씩 게시했다. 이 기록은 공개 호스팅 환경에서의 사례다. 실제 에이전트 호환성과 게시 자동화는 별도 검증 항목이다.

[CI 실행](https://github.com/msaltnet/issue-stage-public-pilot/actions/runs/49983642981) · [Draft PR](https://github.com/msaltnet/issue-stage-public-pilot/pull/2) · [Issue 실행 요약](https://github.com/msaltnet/issue-stage-public-pilot/issues/1#issuecomment-7796202561)
