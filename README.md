# Issue Stage

**One Director. Multiple Projects. Autonomous Night Shift. Evidence-based Quality Improvement.**

> 상태: 사내 On-prem LLM 기반 다중 프로젝트 운영 시스템의 설계와 로컬 병렬 러너 파일럿이다. 사내 배포와 운영 모델 연결은 검수 전이다.

## 비전

한 명의 Director가 여러 소프트웨어 프로젝트에 목표와 우선순위를 부여하면, Studio가 작업을 계획·배정·실행·검증하고 **사람에게 필요한 승인만 모아 제시**하는 Agent Orchestration & Management Platform.

- **Director = 사람**: 목표 선택, 우선순위, 정책과 최종 승인.
- **Studio = Control Plane**: Task Ledger, 실행 스케줄링, Agent 관리, 상태/증거/권한.
- **Agents = 실행 엔진**: **OpenCode 및 Claude Code**를 교체 가능한 어댑터로 사용.
- **Models = On-prem 중심**: 기업에서 승인한 사내 LLM API/Gateway만 사용. 엔드포인트와 모델은 배포 환경별로 등록.
- **Artifacts = 프로젝트 저장소**: 코드, 테스트, PR 등은 각 프로젝트의 승인된 Git 저장소에 보존.

**핵심 가치**는 Agent 수 자체가 아니라, **한 사람이 낮에 목표를 정하고 밤에 검증 가능한 진척을 축적하도록 만드는 장기 자율 운영 능력**이다.

## 제품의 핵심 운영 방식

**Director는 Agent와 목적·완료 조건을 정하고, Studio는 위임 범위에서 필요한 일을 찾아 품질을 검증하며, 마지막에는 Director와 Agent가 같은 결과 버전을 함께 검수한다.** Night Shift는 이 흐름을 야간 여유 용량에서 이어가는 실행 모드다.

## 제품 MVP 검토안

1. 사용자가 Idea를 선택하면 Planner가 기대 결과, 실패 사례, 확인 방법을 초안으로 만든다. 사용자가 기준과 범위를 확정하고 실행을 위임한다.
2. Studio가 기준별 실패·미검증 항목을 보고 조사·구현·독립 검증을 배정한다. 범위 안의 재작업은 스스로 수행하고 별도 목표는 Idea로 제안한다.
3. 검수 Agent가 후보 SHA의 기준별 근거와 남은 위험을 제시한다. 사용자는 근거를 열어 수락하거나 재작업을 요청한다.
4. 위임부터 검수까지 결정과 근거를 기록한다. 다음 유사 업무에서는 사용자가 채택한 프로젝트 선호를 초안에 반영한다.

첫 검증 범위는 **1명 · 1개 프로젝트 · 연속된 유사 업무 2건**이다. 이후 다중 프로젝트, 야간 스케줄링, 검토용 PR과 Mission Control로 확장한다. 현재 로컬 파일럿의 구현 범위와 새 설계의 단계별 완료 조건은 [제품 리뷰와 진행 계획](docs/roadmap.md)에 정리했다.

## 사내 GitHub와 병렬 실행 파일럿

1. 프로젝트 저장소의 Issue에 문제, 변경 범위, 완료 기준을 기록한다. 새 Issue는 `Idea`로 취급하며 Director가 선택한 작업에만 실행을 위임한다.
2. 스케줄러 하나가 허용된 저장소의 Issue를 주기적으로 읽는다. 승인된 요구사항 버전과 실행 슬롯을 확인하고 Studio Ledger에서 선점한 Task를 빈 러너에 배정한다.
3. 여러 러너가 서로 다른 Issue를 병렬로 처리한다. Issue 하나에는 코드 수정 러너 한 개를 배정하고, 격리된 작업 공간에서 수정 → 테스트 → 독립 리뷰를 정해진 한도 내에서 반복한다.
4. 검증된 후보 SHA와 테스트·리뷰 근거를 연결된 Draft PR에서 확인한다. PR 생성은 별도 권한이 필요하며 병합·배포는 각각 대상 버전에 대한 사람의 승인을 받는다.

P0에서 Issue 1건의 수동 흐름을 검증한다. P1에서 단일 Task의 개선·재개를 검증한 뒤, P2에서 샘플 Issue 2건을 러너 2개로 처리하며 중복 배정과 중단 후 복구를 확인한다. 이후 같은 스케줄러에 야간 시간대와 LLM 용량 조건을 적용한다. [단계별 검증 기준](docs/roadmap.md)

로컬 파일럿은 JSON 샘플 Issue 또는 공개 GitHub에서 명시적으로 선택한 Issue를 읽고 SQLite Ledger로 배정·반복·복구 흐름을 실행한다. Git 후보 모드는 OpenCode와 Claude Code의 수정 제안을 받아 로컬 커밋을 만들고, 테스트와 분리된 리뷰를 거쳐 필요하면 다음 회차를 실행한다. [실행 방법과 검수 항목](docs/runner-validation.md)

## 프로젝트 관계와 경계

Issue Stage는 소프트웨어 개발 Issue의 단계별 실행과 검증을 위한 독립 저장소다. [msalt-studio](https://github.com/msaltnet/msalt-studio)에서 이 저장소를 고정 커밋의 서브모듈로 연결한다. 두 프로젝트는 실행 상태, 권한, 운영 보드, 데이터 저장소를 각자 관리한다.

사내 소스 코드, 키, 내부 URL, 모델 식별자, 망 구성, 사용자·고객 데이터는 **개인 GitHub 저장소가 Private여도 이곳에 기록하지 않는다.** 사내 승인된 저장소와 실행 환경에서 별도로 구현한다.

## 로컬 시작

Linux와 Python 3.11 이상에서 이 저장소 루트로 이동해 실행한다.

```sh
python3 -m unittest discover -s tests -v
python3 -m studio_runner --help
```

[샘플 Issue로 실행하기](docs/runner-validation.md#로컬-재현) · [단계별 워크플로](docs/staged-workflow.md)

## 설계 문서

- [제품 요구사항 (PRD)](docs/prd.md)
- [아키텍처와 상태 모델](docs/architecture.md)
- [OpenCode / Claude Code Runtime 어댑터](docs/agent-runtime.md)
- [Task · 승인 계약](docs/task-contract.md)
- [보안과 사내 운영 경계](docs/security.md)
- [Autonomous Night Shift](docs/autonomous-night-shift.md)
- [Continuous Quality Improvement Loop](docs/quality-improvement-loop.md)
- [단계별 로드맵 / 검증 기준](docs/roadmap.md)

## 우선 결정할 사항

- 사내 LLM이 지원하는 **API 형식, 모델별 tool calling, 최대 컨텍스트, 동시 처리량**.
- Claude Code의 요구 API/인증/네트워크 동작과 사내 정책의 호환성. **OpenAI-compatible API만으로 동작한다고 가정하지 않는다.**
- 사내 Git 호스트와 PR API, Worker/Container 실행 권한.
- 사내 보안 승인 범위에서만 처리할 데이터 등급과 로그 보존 정책.

**현재 구현은 CLI 기반 로컬 러너와 두 Agent 어댑터다.** `--workflow`는 Issue 작성·검토부터 구현·병렬 리뷰·QA까지 개별 Run을 배정하고, 사람의 실행 위임과 개입을 CLI 대기열로 받는다. 사내 GitHub 연결, 운영 API와 PostgreSQL, 웹 대시보드는 설계 단계이며 운영 모델·Gateway 검증은 남아 있다. [단계별 워크플로 실행 방법](docs/staged-workflow.md)
