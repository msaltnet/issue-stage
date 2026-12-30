# GitHub Enterprise Server 폴링 러너

GitHub Actions와 인바운드 웹훅 없이 사내 Linux 호스트에서 실행한다. 별도 DB나 웹 서버를 설치하지 않는다. **GHES의 라벨·댓글·PR·커밋이 유일한 상태**이고, 러너는 진행 상황과 로그만 파일로 남긴다. 같은 저장소에 러너 여러 개를 띄울 수 있다.

라벨의 의미와 승인·병합 규칙은 [라벨 안내](label-approval.md)에서 설명한다. 이 문서는 설치와 운영을 다룬다.

## 1. 먼저 읽기 전용으로 연결하기

예제 설정은 조회 전용이다. 작업을 실행하려면 [라벨 승인 정책](label-approval.md#운영자-최초-설정)을 설정한다.

준비물은 Python 3.11 이상, Git, 사내 GHES HTTPS 접근 권한, 전용 봇 계정이다. 운영자만 쓸 수 있는 전용 폴더에 [예제 설정](../deploy/ghes/runner.example.json)을 복사한다. 공개 저장소에 실제 URL·토큰·업무 정보를 커밋하지 않는다.

```bash
umask 077
mkdir -p deploy/ghes/config
cp deploy/ghes/runner.example.json deploy/ghes/config/runner.json
```

- github.base_url은 경로나 끝 슬래시가 없는 HTTPS 원점이다. 러너가 /api/v3와 /api/graphql을 덧붙인다. 사설 CA는 github.ca_bundle에 신뢰할 PEM 파일 절대 경로를 넣는다. 컨테이너에서는 /etc/issue-stage/company-ca.pem처럼 컨테이너 안의 경로를 쓴다. 인증서 검증을 끄거나 리다이렉트에 토큰을 전달하지 않는다.
- github.bot에는 실제 PAT 소유자 로그인, projects에는 허용한 owner/repo, 기준 브랜치, 독립 리뷰어 로그인을 설정한다. 여러 프로젝트는 배열에 추가한다.
- runner.publish 기본값은 false다. JSON은 추가 패키지 없이 읽는다. 호스트에서 YAML을 쓰려면 PyYAML이 필요하다. 배포 이미지는 JSON을 기준으로 한다.
- PAT는 비밀 저장소에서 GHES_TOKEN 환경변수로 주입한다. 셸 명령행, JSON, Git URL에 토큰을 쓰지 않는다.

**봇 계정은 러너만 쓴다.** 러너는 봇이 작성한 Issue를 모두 자신이 만든 하위 Issue로 보고, 확인되지 않는 것은 실행하지 않는다. 일반 Issue는 사람 계정으로 등록한다. `github.bot`을 바꾸면 이전 계정이 남긴 기록, PR, 하위 Issue를 인정하지 않아 일반 Issue도 이어 가지 못한다. 진행 중인 Issue와 Mission을 모두 마친 뒤 바꾼다.

봇에는 지정한 저장소에만 다음 권한을 준다.

| 용도 | 필요한 권한 |
| --- | --- |
| 조회 | 계정, Issue와 이벤트·선행 관계, 브랜치, PR과 리뷰, 커밋 상태와 체크 |
| 진행 | Issue 라벨·댓글·닫기, 커밋 상태, PR 생성. Mission을 쓰면 Issue 생성 |
| Git | `issue-stage/*` 브랜치와 `refs/issue-stage/claims/*` 참조의 생성·변경·삭제 |
| 자동 병합 | 기준 브랜치에 PR 병합. Mission의 하위 PR은 `issue-stage/<Mission 번호>` 브랜치에 병합. `auto_merge: false`이면 주지 않는다 |

봇이 보호 브랜치에 직접 push하거나 보호 규칙을 우회하거나 배포하는 권한은 서버 정책으로 막는다. 자동 병합을 쓰는 저장소에는 필수 CI와 "병합 전 최신 상태 필수" 규칙을 켜 두기를 권한다. Mission을 쓰면 `issue-stage/*` 브랜치로 향하는 PR에서도 CI가 실행되게 한다. CI가 없는 하위 PR은 러너의 검사와 리뷰만 통과하면 병합된다.

```bash
python3 -m issue_stage.runner once --config deploy/ghes/config/runner.json --log-dir .runner-logs
```

[Issue 양식](label-approval.md#요청자용-issue-본문-예시)으로 작성한 Issue에 `human:ready`를 붙이고 실행하면 `PENDING`과 다음에 할 일이 표시된다. 조회 전용에서는 아무것도 쓰지 않는다. `OBSERVED`만 보이면 프로젝트에 `label_approval`이 없는 것이다.

## 2. 실행 환경

- allowed_files는 정확한 상대 경로다. 디렉터리 와일드카드, 숨김 경로, 심볼릭 링크, 서브모듈, 파일 삭제·이름 변경은 지원하지 않는다. 추적 파일 1만 개, 원본 합계 16 MiB, 에이전트 응답 16 MiB 이내의 소형 프로젝트를 대상으로 한다.
- 설정과 검사 명령은 신뢰된 운영자 영역에 둔다. Issue·리뷰·코드 내용은 신뢰하지 않고 지침과 분리된 데이터로 전달한다. 기존 `approvals` 항목은 호환성을 위해 읽지만 실행 권한을 부여하지 않는다.
- 게시용 Docker 데몬은 **러너 전용 rootless 데몬**을 사용한다. 공유 호스트의 관리자 소켓을 마운트하지 않는다. 소켓 접근자는 해당 데몬을 제어할 수 있다. 작업 컨테이너에는 소켓과 PAT를 전달하지 않는다.
- 프로젝트 image는 사전에 검증하고 내려받은 digest 고정 이미지다. python3, git, 승인된 OpenCode CLI, 오프라인 테스트 의존성과 사내 게이트웨이 설정을 준비한다. 모델은 agent.model로 선택한다. UID 65534, 빈 HOME=/tmp, 읽기 전용 루트 파일시스템에서 동작해야 한다. 이미지에 토큰을 넣지 않는다. 네트워크 단위로 인증하는 별도 사내 게이트웨이 등 환경에 맞는 인증 수단이 필요하다.
- network는 운영자가 사전에 만든 프로젝트 전용 네트워크다. 호스트 방화벽에서 승인된 모델 게이트웨이 외 통신을 차단한다. Docker 네트워크 이름만으로 목적지를 제한할 수 없다. CLI 플러그인·도구·업데이트와 프로젝트 설정에 의한 동작을 사전 검증한다.
- 작업에는 .git을 제외한 파일 사본을 보낸다. 계획과 리뷰는 읽기 전용이라 파일을 바꿔도 반영하지 않는다. 구현은 허용된 경로의 결과만 새 커밋에 적용한다. 허용되지 않은 기존 파일을 바꾸거나 지우면 실패하고, 테스트 캐시처럼 새로 생긴 파일은 버린다. 검사 명령 checks.ut, checks.e2e, checks.docs는 셸 문자열이 아닌 인자 배열이며, 각각 별도 네트워크 차단 컨테이너에서 실행된다. 작업당 CPU 1개, 메모리 1 GiB, 프로세스 128개, 명령별 timeout_seconds 제한을 둔다.
- 에이전트 지침은 `issue_stage/runner/prompts/`에 있다. 일반 Issue는 `plan.md`, `implement.md`, `rework.md`, `review.md`를 쓴다. Mission은 계획에 `mission-plan.md`, 하위 Issue를 정할 때 `delegate.md`를 쓰고, 하위 Issue는 계획과 리뷰에 `child-plan.md`와 `child-review.md`를 쓴다. 코드처럼 리뷰하고 바꾼다. 구현을 시작할 때 사용한 지침의 해시를 Issue 댓글에 남긴다. 대상 저장소의 `AGENTS.md`는 프로젝트 관례를 알려 주는 용도로만 읽는다.
- 기본 폴링 간격 30초, 예제 동시 프로젝트 최대 3개, 프로세스 전체 검사 슬롯 6개다. 업무 시간 제한이 필요하면 최상위에 `"schedule":{"timezone":"Asia/Seoul","start":"22:00","end":"07:00"}`을 추가한다. 시작 포함·종료 제외이며 자정을 넘길 수 있다.

## 3. 실행, 중지와 재시작

게시 환경과 권한을 점검한 뒤에만 runner.publish를 true로 설정한다. 호스트에서 실행하면 Docker CLI와 전용 소켓 경로인 DOCKER_HOST가 필요하다.

```bash
python3 -m issue_stage.runner start --config deploy/ghes/config/runner.json --log-dir .runner-logs
```

`start`는 감시 프로세스를 실행하고, 감시 프로세스가 러너를 자식 프로세스로 띄운다. `once`는 감시 없이 한 주기만 실행한다.

| 상황 | 동작 |
| --- | --- |
| 러너가 비정상 종료 | 다시 시작한다. 10초부터 최대 5분까지 간격을 늘리며 계속 시도한다. |
| 진행 신호가 3분간 없음 | 응답 없음으로 보고 종료한 뒤 다시 시작한다. 제한 시간 안의 긴 작업은 정상이다. |
| 감시 프로세스나 호스트가 종료 | Compose의 `restart: unless-stopped` 또는 systemd의 `Restart=always`로 다시 시작한다. |
| 설정 파일 변경 | 진행 중인 작업을 멈추고 새 설정으로 다시 시작한다. 설정이 잘못되면 고칠 때까지 재시도한다. |
| Ctrl+C, SIGTERM, `docker compose stop` | 종료하고 재시작하지 않는다. |

- 새 작업만 막고 조회는 유지하려면 `runner.paused`를 `true`로 바꾼다.
- 러너를 종료하면 그 러너의 작업 컨테이너도 제거한다. 이미 전송한 Git·API 요청은 완료될 수 있다. 다음 러너가 GitHub를 다시 읽어 이어 간다.
- Issue 하나만 멈추려면 `human:stop`을 붙인다. 실행 중에는 15초와 폴링 간격 중 짧은 간격으로 확인한다. API 지연에 따라 감지가 늦어질 수 있다.

### 여러 러너

같은 설정으로 여러 호스트에서 `start`를 실행하면 된다. 쓰기 전에 대상 저장소의 Git 참조 `refs/issue-stage/claims/<번호>`로 Issue를 점유하므로 한 Issue는 한 러너만 처리한다.

- 점유는 10분 뒤 만료되고 작업 중에는 2분마다 갱신한다. 러너가 죽으면 만료된 뒤 다른 러너가 이어받는다.
- 점유를 잃은 러너는 작업을 멈춘다. push와 병합은 예상 SHA를 지정하므로 늦게 도착해도 거부된다.
- 구분하기 쉽게 `--name`이나 환경변수 ISSUE_STAGE_NAME으로 별칭을 정한다. Issue 댓글과 로그 폴더 이름에 쓰이므로 내부 호스트 이름은 넣지 않는다.
- 작업 수는 러너별 한도의 합이다. 같은 토큰을 쓰면 GitHub 요청 한도도 함께 쓴다.
- 설정은 모든 러너에서 같아야 한다. 다르면 러너마다 계획을 따로 게시하고 서로 다른 한도로 진행할 수 있다.

### Docker Compose

저장소 루트에서 실행한다. 이미지 빌드에는 Python 기본 이미지와 Debian 패키지 접근이 필요하다. 폐쇄망이라면 승인된 환경에서 빌드한 이미지를 반입한다. config 폴더와 파일은 컨테이너 사용자(기본 UID 10001)가 읽을 수 있게 준비한다.

```bash
docker compose -f deploy/ghes/compose.yaml up -d --build
docker compose -f deploy/ghes/compose.yaml logs -f poller
docker compose -f deploy/ghes/compose.yaml exec poller python3 -B -m issue_stage.runner status --log-dir /logs
docker compose -f deploy/ghes/compose.yaml stop
```

기본 Compose에는 Docker 소켓이 없다. 게시 시에는 전용 서비스 계정과 CLI 경로, rootless 소켓과 로그 디렉터리를 지정한다. 아래 예시는 Linux에서 실행한다.

```bash
export RUNNER_UID=$(id -u) RUNNER_GID=$(id -g)
export DOCKER_CLI=$(command -v docker)
export RUNNER_SOCKET="$XDG_RUNTIME_DIR/docker.sock"
export RUNNER_LOGS="$HOME/issue-stage-logs"
mkdir -m 700 -p "$RUNNER_LOGS"
docker compose -f deploy/ghes/compose.yaml -f deploy/ghes/compose.publish.yaml up -d --build
```

운영 계정은 root가 아니어야 한다. Docker CLI는 컨테이너와 호환되는 Linux 바이너리여야 한다. 게시 중에는 같은 두 파일을 지정해 stop, logs, exec를 사용한다. PAT가 노출될 수 있으므로 렌더링된 Compose 설정이나 inspect 전문을 공유하지 않는다.

## 4. 진행 상황과 로그

```bash
python3 -m issue_stage.runner status --log-dir .runner-logs
```

| 파일 | 내용 |
| --- | --- |
| `<별칭>/progress.json` | Issue별 단계, 그 단계가 시작된 시각, 시도 횟수, PR, 다음 차례. 하위 Issue는 `parent`에 Mission 번호, 기다리는 Mission은 `waiting`에 열린 하위 Issue가 있다. `status`가 보여 주는 내용 |
| `<별칭>/runner.log` | 단계 변경, 오류, 재시작의 시간순 이력. 한 줄에 JSON 하나 |
| `<별칭>/runs/<저장소>-<Issue>-<실행>.log` | 에이전트와 검사의 출력 |

- **러너는 이 파일을 판단에 쓰지 않는다.** 지워지거나 저장에 실패해도 작업은 계속하고, 저장 실패는 표준 오류에 알린다.
- `progress.json`의 `updated_at`이 오래됐다면 러너가 멈춘 것이다. `status`는 그 호스트의 러너만 보여 준다. 전체 현황은 GitHub에서 라벨로 확인한다.
- 실행 로그에는 소스 코드와 업무 내용이 들어갈 수 있다. 소유자만 읽을 수 있게 저장하고 러너의 토큰은 가린다. **그 밖의 비밀 값은 가리지 못하므로** 접근을 제한하고 공유하지 않는다. 30일이 지난 실행 로그는 지운다.
- `once`의 종료 코드 0은 정상, 1은 확인이 필요한 Issue나 조회 실패, 2는 설정 오류다.

## 5. 복구

별도 복구 명령은 없다. 러너가 GitHub를 다시 읽고 이어서 진행한다.

| 중단 시점 | 다음 러너의 동작 |
| --- | --- |
| 계획 판단, 리뷰, 검사 중 | 원격 코드가 그대로이므로 다시 실행한다. |
| 구현 중, push 전 | 시도 한 번으로 세고 한도 안에서 다시 구현한다. |
| push나 병합 요청 후 | 실제 브랜치와 PR을 확인하고 다음 단계로 간다. |

- 같은 단계와 같은 커밋에서 3회 연속 중단되면 `agent:blocked`가 된다. 원인을 해결하고 라벨을 떼면 재개한다.
- 응답을 받지 못한 쓰기는 다음 주기에 다시 읽고, 반영되지 않았을 때만 다시 실행한다.
- 요청 한도를 넘으면 서버가 알려 준 시간만큼 기다린다. 권한이 없어 거부된 조회는 해당 Issue만 `HOLD`로 둔다. 모든 프로젝트를 조회하지 못하면 확인 간격을 최대 5분까지 늘린다. 조회 결과가 1,000건 이상이면 일부만 보고 판단하지 않고 `HOLD`로 둔다. Mission은 자신의 첫 하위 Issue를 만든 뒤 갱신된 `agent:delegated` Issue를 닫힌 것까지 저장소 전체에서 조회하므로, 이 수가 약 1,000건이 되면 `HOLD`가 된다. 오래 걸리는 Mission을 줄이고 Mission을 더 작게 나눈다.
- 점유 참조는 직접 지우지 않는다. 만료되면 자동으로 넘어간다. 저장소 쓰기 권한이 있는 사람은 점유 참조와 봇 댓글을 지울 수 있으므로 신뢰할 수 있는 사람에게만 권한을 준다.

## 6. 검증 범위

```bash
python3 -m unittest discover -s tests -p 'test_runner*.py' -v
PYTHONPATH=. python3 deploy/ghes/smoke.py
```

테스트는 가상 API 응답과 루프백 서버, 실제 Git, 로컬 Docker의 Python 대역을 사용한다. 일반 Issue 전체 흐름의 모든 GitHub 쓰기 직전과 직후에 러너를 강제 종료하는 시험과 여러 러너의 동시 실행 시험을 포함한다. Mission은 가상 GitHub와 실제 Git으로 시험한다. Mission의 강제 종료 시험은 시작부터 `agent:needs-review`까지 Mission 자신의 모든 쓰기 직전과 직후를 다루며, 이때 하위 Issue는 시험 코드가 대신 끝낸다. 이 전수 시험의 대상은 하위 Issue가 하나이고 수정 작업이 없는 흐름이다. 하위 Issue의 실행과 수정 흐름은 일부 지점에서만 종료하고, 마지막 리뷰 이후의 쓰기는 다루지 않는다. Docker 검증에는 로컬 python:3.12-slim 이미지가 필요하다.

Mission에는 알려진 한계가 두 가지 있다.

- 하위 Issue를 만들기 직전의 승인 확인과 생성 요청 사이에 중지하면 그 Issue 하나는 만들어질 수 있다. Mission이 중지된 동안 실행되지는 않는다.
- 러너는 병합 직전에 PR의 대상 브랜치를 다시 확인하지만, GitHub의 병합 API에는 대상 브랜치를 고정하는 방법이 없다. 확인과 병합 사이에 누가 대상을 바꾸면 막지 못한다. 진행 중인 PR의 대상 브랜치는 바꾸지 않는다.

**실제 GHES와 모델에서는 아직 확인하지 않았다.** 첫 게시는 승인된 비민감 샘플 저장소에서 다음을 확인하며 진행한다.

- 봇이 `refs/issue-stage/claims/*`를 만들고 지울 수 있는지
- 선행 관계 조회에 필요한 PAT 권한
- Draft 해제와 병합 API, 브랜치 보호 규칙과의 조합
- OpenCode가 지침대로 응답 파일을 만드는지, 자동 승인과 자동 병합 판단이 적절한지. 처음에는 `auto_approve`와 `auto_merge`를 `false`로 두고 시작하기를 권한다.
- Mission을 쓴다면 봇이 Issue를 만들 수 있는지, 에이전트가 작업을 알맞게 나누는지. 처음에는 `max_children`을 2~3으로 작게 두기를 권한다.
