# Issue Mode MVP 실행 가이드

Linux, Git, Python 3.11 이상이 있는 저장소 루트에서 실행한다. 모델 호출이나 외부 쓰기 없이 승인된 가상 Issue 세 건을 임시 Git 저장소에서 처리한다. 실제 GitHub 조회는 별도 읽기 전용 명령이다.

## 한 번 실행하고 아침에 다시 보기

```bash
state=$(mktemp -d)
python3 -m issue_stage.shift demo --state-dir "$state"
python3 -m issue_stage.shift brief --state-dir "$state"
```

첫 명령은 고정된 시각과 [가상 부하](../fixtures/load.json)를 사용한다. 실행 JSON에는 실제 작성자 공통 구간, CPU 시간, 최대 RSS와 `morning`이 들어 있다. 같은 상태 디렉터리로 다시 호출하면 이전 Issue는 다시 쓰지 않는다. 재사용 기록으로 새 동시성을 입증할 수 없어 전체 결과는 HOLD다. `brief`는 잠금과 체크섬, 입력, 점유 파일을 확인하고 이전 결과를 읽는다. 상태 디렉터리를 이동하거나 복제하지 않는다.

| 결과 | 의미와 다음 행동 |
| --- | --- |
| PASS | 가상 배치에서 작성자 공통 구간과 세 프로젝트 검사가 확인됨 |
| WAIT / BUSY | 조건 미충족 또는 실행 중. 사유를 확인하고 같은 상태로 재조회 |
| STALE / BLOCKED / UNKNOWN | 입력·부하 변경, 실행 중단 또는 결과 불명. 점유를 보존하고 확인 |
| REVIEW | 후보 검사가 통과했으나 독립 리뷰 근거가 더 필요함 |
| NEEDS_REVIEW | M3 근거를 갖춘 가상 후보. 사람이 PR과 정확한 SHA를 확인할 차례 |

실행 종료 코드는 PASS 0, 보류 1, 잘못된 입력이나 상태 2다. 읽기 전용 brief는 보고서 생성 성공 시 0이다. 어떤 명령도 병합·배포하지 않는다.

## 시간과 용량을 적용하는 방법

`demo` 외에는 실제 UTC 시계를 쓴다. [시간 정책](../fixtures/night.json)과 [부하](../fixtures/load.json)는 형식 예제다. 다음 예제는 현재 시각부터 5분인 실험 창을 만들고, 가상 부하를 한 번 기록한다.

```bash
root=$(mktemp -d)
python3 - "$root" <<'PY'
from datetime import datetime, timedelta, timezone
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
now = datetime.now(timezone.utc)
def stamp(time):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ")
for name, fields in [
    ("night", dict(start=stamp(now), end=stamp(now + timedelta(minutes=5)))),
    ("load", dict(observed=stamp(now))),
]:
    data = json.loads(pathlib.Path(f"fixtures/{name}.json").read_text())
    (root / f"{name}.json").write_text(json.dumps(dict(data, **fields)))
PY
python3 -m issue_stage.shift schedule --state-dir "$root/state" --policy "$root/night.json" --metrics "$root/load.json"
python3 -m issue_stage.shift brief --state-dir "$root/state" --policy "$root/night.json"
```

- `tick`은 즉시 한 번 판단한다. `schedule`은 종료가 24시간 이내인 한 구간에서 최대 30초 간격으로 재평가한다. 창은 시작 포함, 종료 제외다. 배치를 한 번 시도하거나 긴급 중지를 관측하거나 종료 시각에 도달하면 끝난다. 상주 서비스나 반복 예약을 설치하지 않는다.
- 신뢰된 수집기가 자기 배치 사용분을 제외하고 배정 가능한 슬롯을 같은 파일에 원자적으로 갱신해야 한다. 예제에서는 CI 9개(작성자 3, 검사 6)와 모델 3개 외에 각각 1개를 남긴다. 부분 배정은 하지 않는다. 누락·미래·오래된 측정값, 우선 서비스 부하, 용량 부족 시 배정하지 않는다. 실제 모델과 CI 제공자의 지표 수집기는 포함하지 않는다.
- 실행 중 `emergency_stop`을 true로 설정하면 다음 확인 지점에서 중단한다. 이미 시작한 외부 명령은 기존 기한까지 남을 수 있다. 중지 관측 이후 같은 실행에서 재개하지 않는다. 이미 점유한 Issue는 자동 재작성하지 않는다. 배정 전 대기는 같은 정책과 상태로 재시도할 수 있다.
- 한 승인 배치에는 하나의 신뢰된 전용 상태 디렉터리를 쓴다. 이 경로는 단일 호스트용이다. [M4 감독 실행](m4.md)의 중단된 UNKNOWN 회수 기능과 야간 실행은 별도 모드다.

## 독립 검토와 승인 목록

`brief --reviews <directory>`에 별도로 관리하는 신뢰된 검증 기록을 연결할 수 있다. 각 프로젝트 폴더(atlas, beacon, canopy)에 [M3 계약](m3.md)의 policy.json, snapshot.json, readback.json을 둔다. candidate.run은 해당 행의 evidence_run과 같아야 한다. Issue, revision, 기준 SHA, 후보 SHA와 승인된 AC를 검사하고 시도·시간 한도는 Issue 예산을 넘지 않게 제한한다. 후보가 만든 증거를 승인 입력으로 쓰면 안 된다.

approval_queue는 재조회까지 통과한 후보의 PR과 정확한 SHA만 담는다. 기본 데모에는 독립 리뷰가 없어 빈 목록이 정상이다. 가상 후보의 승인 근거를 실제 병합에 사용할 수 없다.

## 실제 GitHub 결과 확인

```bash
python3 -m issue_stage.queue
```

인증된 GitHub CLI로 msaltnet/issue-stage의 main 대상 열린 PR 및 네 워크플로 결과를 GET으로 두 번 조회한다. 동일 저장소, 기준·후보 SHA, PR 번호, 브랜치, 실행 및 시도 번호가 일치해야 한다. 누락·중복·실패·조회 변경 또는 100건 이상이면 보류한다. 모든 검사가 성공해도 REVIEW까지만 표시한다. GitHub의 실제 승인과 AC를 자동 판정하지 않는다.

이 저장소는 GitHub Actions 워크플로를 제거했다. 따라서 새 PR의 네 검사는 모두 `MISSING`, 판정은 `HOLD`로 나온다. 지금은 열린 PR과 정확한 SHA를 확인하는 용도로만 쓴다.

워크플로를 제거하기 전 PR의 M4 runner fan-out 실행 요약에는 세 러너의 첫 UT, 재시도 UT·E2E·Docs, 후보 SHA와 실행 링크가 남는다. 이 경로는 고정된 [러너 실험](m4.md)이며 야간 실행과 별개다. 실제 세 프로젝트에 대한 에이전트 실행, 조직 전체 자원 제한과 분산 잠금, Mission Mode는 미검증이다.
