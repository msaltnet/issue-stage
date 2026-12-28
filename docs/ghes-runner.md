# GitHub Enterprise Server 폴링 러너

GitHub Actions와 인바운드 웹훅 없이 사내 Linux 호스트 한 대에서 실행한다. 별도 DB나 웹 서버를 설치하지 않는다. GHES가 Issue·PR·리뷰·커밋의 정본이고, 러너는 전용 디렉터리에 처리 단계와 체크포인트를 보관한다. 이 모드는 선택 사항이며 기존 Actions 실험을 바꾸지 않는다.

## 1. 먼저 읽기 전용으로 연결하기

프로젝트에서 [라벨 승인 모드](label-approval.md)를 사용하면 아래의 Issue별 설정 등록을 생략합니다. 라벨 모드 전용 양식과 승인 순서를 따르세요.

준비물은 Python 3.11 이상, Git, 사내 GHES HTTPS 접근 권한, 전용 봇 계정이다. 운영자만 쓸 수 있는 전용 폴더에 [예제 설정](../deploy/ghes/runner.example.json)을 복사한다. 공개 저장소에 실제 URL·토큰·업무 정보를 커밋하지 않는다.

```bash
umask 077
mkdir -p deploy/ghes/config
cp deploy/ghes/runner.example.json deploy/ghes/config/runner.json
```

- github.base_url은 경로나 끝 슬래시가 없는 HTTPS 원점이다. 러너가 REST 요청에 /api/v3를 덧붙인다. 사설 CA는 github.ca_bundle에 신뢰할 PEM 파일 절대 경로를 넣는다. 컨테이너에서는 /etc/issue-stage/company-ca.pem처럼 컨테이너 안의 경로를 쓴다. 인증서 검증을 끄거나 리다이렉트에 토큰을 전달하지 않는다.
- github.bot에는 실제 PAT 소유자 로그인, projects에는 허용한 owner/repo, 기준 브랜치, 독립 리뷰어 로그인과 필요시 assignee를 설정한다. 프로젝트마다 한 작성자만 허용한다. 여러 프로젝트는 배열에 추가한다.
- PAT는 비밀 저장소로 GHES_TOKEN 환경변수에 주입한다. 셸 명령행, JSON, Git URL에 토큰을 쓰지 않는다. 읽기에는 계정·Issue·브랜치·PR·리뷰 조회가 필요하다. 게시 시에는 지정 저장소의 Git 읽기와 작업 브랜치 쓰기, Draft PR 생성, Issue 댓글과 커밋 상태 쓰기가 추가된다. 봇의 보호 브랜치 직접 쓰기·병합·배포는 서버 정책으로 차단한다.
- runner.publish 기본값은 false다. JSON은 추가 패키지 없이 읽는다. 호스트에서 YAML을 쓰려면 PyYAML이 필요하다. 승인 키는 문자열로 인용한다. 배포 이미지는 JSON을 기준으로 한다.

```bash
python3 -m issue_stage.runner once --config deploy/ghes/config/runner.json --state-dir .runner-state
python3 -m issue_stage.runner status --state-dir .runner-state
```

대상 Issue를 열고 agent:ready 라벨을 붙인다. OBSERVED 행의 issue, revision과 프로젝트의 base를 확인한다. revision은 제목과 본문을 JSON 배열로 직렬화해 SHA-256으로 계산한 값이다. 댓글과 갱신 시각은 포함하지 않는다. 변경분만 출력하므로 첫 조회 로그를 보존한다. 20주기마다 전체를 다시 확인한다.

## 2. 승인과 실행 환경

라벨은 후보를 찾는 신호다. 권한 있는 운영자가 실제 내용을 검토한 뒤 프로젝트의 approvals에 명시적으로 승인한 Issue만 넣는다. 예시 해시를 관측한 값으로 바꾼다.

```json
{
  "7": {
    "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "base_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "files": ["src/item.py"],
    "acceptance": "AC-1: 빈 목록과 정상 목록을 모두 처리하고 기존 API를 유지한다.",
    "max_attempts": 2
  }
}
```

- files는 정확한 상대 경로다. 디렉터리 와일드카드, 숨김 경로, 심볼릭 링크, 서브모듈, 파일 삭제·이름 변경은 지원하지 않는다. 추적 파일 1만 개, 원본 합계 16 MiB, 에이전트 응답 JSON 16 MiB 이내의 소형 프로젝트를 대상으로 한다.
- 승인 파일과 실행 명령은 신뢰된 운영자 영역에 둔다. Issue·리뷰 텍스트는 신뢰하지 않는다. 변경 가능한 파일에 테스트·검증 스크립트·보안 정책을 포함하지 않는다. 설정 변경 시 실행을 중지하고 재시작한다. 기존 Issue의 계약이 바뀌면 자동 이관하지 않는다.
- 게시용 Docker 데몬은 **러너 전용 rootless 데몬**을 사용한다. 공유 호스트의 관리자 소켓을 마운트하지 않는다. 소켓 접근자는 해당 데몬을 제어할 수 있다. 작업 컨테이너에는 소켓과 PAT를 전달하지 않는다.
- 프로젝트 image는 사전에 검증하고 내려받은 digest 고정 이미지다. python3, git, 승인된 OpenCode CLI, 오프라인 테스트 의존성과 사내 게이트웨이 설정을 준비한다. 모델은 agent.model로 선택한다. UID 65534, 빈 HOME=/tmp, 읽기 전용 루트 파일시스템에서 동작해야 한다. 이미지에 토큰을 넣지 않는다. 네트워크 단위로 인증하는 별도 사내 게이트웨이 등 환경에 맞는 인증 수단이 필요하다.
- network는 운영자가 사전에 만든 프로젝트 전용 네트워크다. 호스트 방화벽에서 승인된 모델 게이트웨이 외 통신을 차단한다. Docker 네트워크 이름만으로 목적지를 제한할 수 없다. CLI 플러그인·도구·업데이트와 프로젝트 설정에 의한 동작을 사전 검증한다.
- 작업에는 .git을 제외한 파일 사본을 보낸다. OpenCode 실행 후 허용된 경로의 결과만 새 커밋에 적용한다. 검사 명령 checks.ut, checks.e2e, checks.docs는 셸 문자열이 아닌 인자 배열이며, 각각 별도 네트워크 차단 컨테이너에서 실행된다. 이미지 진입점 대신 python3을 사용한다. 작업당 CPU 1개, 메모리 1 GiB, 프로세스 128개, 명령별 timeout_seconds 제한을 둔다.
- 기본 폴링 간격 30초, 예제 동시 프로젝트 최대 3개, 프로세스 전체 검사 슬롯 6개다. 업무 시간 제한이 필요하면 최상위에 `"schedule":{"timezone":"Asia/Seoul","start":"22:00","end":"07:00"}`을 추가한다. 시작 포함·종료 제외이며 자정을 넘길 수 있다. 운영 모델 부하 계측은 별도다.

## 3. 실행과 중지

먼저 읽기 전용 once에서 승인 건이 DRY_RUN으로 판정되는지 확인한다. 게시 환경과 권한을 점검한 뒤에만 runner.publish를 true로 설정한다. 호스트에서 실행하면 Docker CLI와 전용 소켓 경로인 DOCKER_HOST가 필요하다.

```bash
python3 -m issue_stage.runner start --config deploy/ghes/config/runner.json --state-dir .runner-state
# 다른 터미널
python3 -m issue_stage.runner status --state-dir .runner-state
python3 -m issue_stage.runner stop --state-dir .runner-state
# 종료 확인 후 중지 표식을 해제하고 다시 start
python3 -m issue_stage.runner resume --state-dir .runner-state
```

start는 포그라운드 루프이고 once는 승인 건마다 한 단계만 진행한다. stop은 중지 표식을 남기며 resume은 표식만 해제한다. status는 최근 주기의 기록과 중지 표식을 보여 주며 생존 확인은 서비스 관리자에서 한다. SIGINT/SIGTERM과 중지 표식은 새 작업을 차단한다. 이미 전송한 Git/API 요청이 완료될 수 있다. 실행 중인 Docker 작업은 중지 시 제거를 시도한다.

### Docker Compose

저장소 루트에서 실행한다. 이미지 빌드에는 Python 기본 이미지와 Debian 패키지 접근이 필요하다. 폐쇄망이라면 승인된 환경에서 빌드한 이미지를 반입한다. config 폴더와 파일은 컨테이너 사용자(기본 UID 10001)가 읽을 수 있게 준비한다.

```bash
docker compose -f deploy/ghes/compose.yaml up -d --build
docker compose -f deploy/ghes/compose.yaml logs -f poller
docker compose -f deploy/ghes/compose.yaml exec poller python3 -B -m issue_stage.runner status --state-dir /state
docker compose -f deploy/ghes/compose.yaml stop
```

기본 Compose에는 Docker 소켓이 없다. 게시 시에는 전용 서비스 계정과 CLI 경로, rootless 소켓과 영구 상태 디렉터리를 지정한다. 아래 예시는 Linux에서 실행한다. 운영 중인 배치의 상태 디렉터리를 교체하지 않는다.

```bash
export RUNNER_UID=$(id -u) RUNNER_GID=$(id -g)
export DOCKER_CLI=$(command -v docker)
export RUNNER_SOCKET="$XDG_RUNTIME_DIR/docker.sock"
export RUNNER_STATE="$HOME/issue-stage-state"
mkdir -m 700 -p "$RUNNER_STATE"
docker compose -f deploy/ghes/compose.yaml -f deploy/ghes/compose.publish.yaml up -d --build
```

운영 계정은 root가 아니어야 한다. Docker CLI는 컨테이너와 호환되는 Linux 바이너리여야 한다. 읽기 모드의 named volume과 게시 모드의 bind mount가 다르므로 게시 모드로 전환하기 전에 쓰기 작업이 없음을 확인한다. 게시 중에는 같은 두 파일을 지정해 stop, logs, exec를 사용한다. PAT가 노출될 수 있으므로 렌더링된 Compose 설정이나 inspect 전문을 공유하지 않는다.

## 4. 상태와 복구

- since에 2분 중첩을 두고 ETag와 조건부 요청을 사용한다. 403/429에는 서버 대기 시간을 반영한다. 검색 목록이 1,000건 이상이면 탐색은 HOLD이고 승인된 건은 별도 직접 조회한다. 승인 건은 매 주기 Issue·기준 브랜치·작업 브랜치·PR·리뷰를 다시 확인한다.
- WORKING → PUSH → PR → STATUS → COMMENT → PUBLISHED 순서로 진행한다. 각 단계 전에 체크포인트를 남긴다. issue-stage/번호 브랜치를 예상 HEAD와 일치할 때만 push한다. 사전 검사 실패 시 push하지 않고 Issue에 실패 요약을 기록한다. PR이 없으면 Draft로 생성한다.
- 독립 리뷰어의 해당 SHA에 대한 CHANGES_REQUESTED는 승인된 횟수 안에서 재작업을 유발한다. APPROVED 후에는 세 검사를 재실행하고 issue-stage/local 상태와 Issue 댓글을 기록한다. 승인 철회를 확인하면 pending으로 되돌린다. CHECKED는 이 러너의 로컬 검사 결과이며 M3 Verified나 병합 권한을 부여하지 않는다. 실제 보호 정책에서 독립 리뷰와 필수 검사를 유지한다.
- 응답이 유실되면 브랜치·PR·커밋 상태·댓글을 재조회한다. 일치하는 근거가 없거나 모호하면 HOLD를 유지한다. WORKING 또는 CHECKING에서 강제 종료된 건도 자동 재실행하지 않는다. 게시 주기 시작 시 io.issue-stage.worker=ghes 라벨이 있는 컨테이너가 남아 있으면 worker_still_present로 모든 신규 작업을 보류한다. 전용 데몬의 잔여 컨테이너와 서버의 실제 결과를 먼저 확인한다. 불명확한 상태에서 장부를 삭제하거나 새 상태 폴더를 만들지 않는다.
- 하나의 상태 디렉터리에 한 러너만 실행한다. 호스트 간 전역 잠금은 없다. 신뢰된 영구 로컬 파일시스템을 사용하고 상태와 설정을 백업한다. 다른 운영자나 러너가 같은 프로젝트를 동시에 관리하면 안 된다.
- 로그는 JSON이며 Issue 번호, 해시, 단계, 오류 종류만 확인한다. 종료 코드 0은 정상 주기, 1은 once 중 보류·실패·예산 한도, 2는 초기화 또는 상태 오류다. 토큰, 원문, 모델 출력과 검사 로그는 게시하지 않는다.

## 5. 검증 범위

```bash
python3 -m unittest discover -s tests -p 'test_runner*.py' -v
PYTHONPATH=. python3 deploy/ghes/smoke.py
```

테스트는 가상 API 응답과 루프백 사설 TLS 서버, 실제 Git, 로컬 Docker의 Python 대역을 사용한다. Docker 검증에는 로컬 python:3.12-slim 이미지가 필요하다. 사내 GHES 버전별 Draft PR, matching-refs, 리뷰·상태 API, 실제 PAT 권한과 OpenCode 모델 연결은 해당 환경에서 별도로 확인해야 한다. 첫 게시 검증은 승인된 비민감 샘플 저장소에서 진행한다.
