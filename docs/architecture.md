# 아키텍처 — Control Plane + CLI Agent Runtime

상태: Draft / 2026-11-23

## 1. 논리 구조

~~~mermaid
flowchart TB
    H[Director / Human Approval] --> UI[Mission Control UI]
    I[Approved Project GitHub Issues] -->|Periodic read| Q
    UI --> API[Studio API / Policy]
    API <--> DB[(Task Ledger / PostgreSQL)]
    API --> PL[Planner / LLM-assisted Proposal]
    API --> Q[Scheduler / Durable Queue]
    Q --> W[Worker / Run Supervisor]
    W --> G[Execution Guard]
    G --> OC[OpenCode Adapter]
    G --> CC[Claude Code Adapter]
    OC --> LLM[Approved On-prem LLM Gateway]
    CC --> CG[Anthropic-compatible Gateway if validated]
    CG --> LLM
    OC --> WS[Isolated Worktree / Container]
    CC --> WS
    WS --> REPO[Approved Project Repository / PR]
    W --> EV[Evidence / Logs / Diff / Tests]
    EV --> DB
    DB --> UI
~~~

**보안 주의**: 화면에 표시되는 논리 경로는 네트워크 접근 허가를 뜻하지 않는다. Claude Code 경로는 호환성·라이선스·네트워크 정책 확인 후에만 활성화한다.

## 2. 계층별 책임

| 계층 | 책임 | 기본 선택 |
| --- | --- | --- |
| UI | Project/Task/Run/Review 시각화와 승인 | Next.js (MVP는 간단한 웹 UI) |
| API | Task CRUD, 권한, 승인·감사, 상태 전이 | FastAPI |
| Ledger | 프로젝트/Task/Run/Artifact/Evidence/Approval 정본 | PostgreSQL |
| Scheduler | 우선순위, 의존성, 동시 실행 슬롯, 중복 방지 | Python 결정적 코드 + DB 기반 영속 Queue |
| Worker | 격리 실행, 타임아웃, 취소·종료, 로그 취합 | Python Worker + 제한된 Container |
| Agent Adapter | CLI 호출·표준화된 결과·오류 분류 | OpenCode / Claude Code |
| Model Gateway | 허용 모델, 인증, 사용량, 라우팅, 제한 | 사내 기존 Gateway 우선 |
| Source/Artifacts | 코드·PR·검증 결과 | 승인된 사내 Git 서비스 |

**MVP는 DB 기반 Queue와 소수 Worker로 시작**하고, 병목이나 다중 Worker 필요성이 검증되면 Redis/전용 큐를 도입한다. LiteLLM도 사내 Gateway에 필요한 기능이 없을 때만 검토한다. 회사 내 사용 가능 여부를 확인하지 않은 도구를 필수 의존성으로 확정하지 않는다.

## 3. 데이터 모델 (초안)

- **Project**: id, repo allowlist, default branch, policy, enabled.
- **Task**: id, project_id, title, objective, scope, allowed_paths, dependencies, priority, status, done_gate, created_by.
- **Run**: id, task_id, attempt, role, agent_engine, model_profile, workspace_ref, status, started_at, ended_at, lease_owner, error_class, retry_count.
- **NightPlan**: id, timezone, execution_window, task_grants, quotas, enabled, pause_policy.
- **QualityCycle/Checkpoint**: task_id, cycle_index, accepted_sha, candidate_sha, baseline_hash, evidence_refs, stop_reason, remaining_budget.
- **Artifact**: id, run_id, kind, immutable reference (branch/commit/diff hash/test report/PR), created_at.
- **Evidence**: id, artifact_id, check_name, result, verifier_id, input_hash.
- **Approval**: id, task_id, action, target_ref, target_digest, actor, granted_at, expires_at, decision.
- **AuditEvent**: actor, action, resource, timestamp, policy_decision, correlation_id (민감 값 제외).

Task/Run/승인 ID는 **Studio 내부 ID**다. 사내 Git Issue/PR ID나 프로젝트 보드 상태와 자동 동일시하지 않는다.

## 4. 상태 머신

**Task:** Idea → Refinement → Ready → In Progress → Needs Review → Done. 정보 부족 시 Needs Input, 사람에 의한 Hold/Cancelled는 별도 상태 또는 플래그로 관리한다.

**Run:** Queued → Starting → Running → Verifying → Succeeded | Failed | Cancelled | Timed Out.

- Task Ready는 자동 실행 허가가 아니다. 실행에 필요한 명시적 위임과 권한/할당량이 있어야 한다.
- Run Succeeded는 Task Done이 아니다. Artifact 검증과 필요한 인간 승인이 선행되어야 한다.
- Reviewer의 실패 판단은 Task를 다시 In Progress로 되돌리기보다 별도 **수정 제안/재작업 Run**을 생성할 수 있다. 단 새 실행 권한을 자동 확장하지 않는다.
- Crash 후 lease 및 외부 PR 상태를 조회한 뒤 재개한다. 결과가 불명확하면 자동 재실행하지 않고 사람이 확인한다.

## 5. 스케줄링과 병렬성

- **동시 실행 단위는 Agent Profile이 아니라 Run**이다.
- 전역 max_runs, 모델별 max_inflight, 프로젝트별 quota, Task별 retry_limit 및 timeout.
- 의존성 DAG가 충족된 Task만 Queue에 등록할 수 있다.
- 스케줄러가 허용된 저장소의 Issue를 읽고 호스트·저장소·Issue 식별자로 기존 연결을 찾는다. 아직 채택되지 않은 Issue는 후보로 남긴다. 채택된 Issue의 실행 위임, 요구사항 버전, 의존성, 실행 슬롯을 확인한 뒤 배정한다.
- Studio Ledger는 Issue별 활성 Task 연결과 코드 수정 점유권을 일관되게 유지한다. 대기 작업 선점은 DB 트랜잭션으로 처리해 반복 조회나 스케줄러 재시작으로 같은 Task가 중복 배정되지 않게 한다.
- 병렬 Task는 각각 전용 브랜치와 격리 Worktree를 사용한다. Issue당 코드 수정 러너는 하나다. 로컬 단계별 워크플로에서는 테스트와 독립 리뷰를 같은 후보 SHA에 고정하고 별도 러너에 배정한다.
- 러너는 각 개선 회차의 단계, 후보 SHA, 검증 결과, 남은 예산을 체크포인트에 저장한다. 스케줄러는 배정과 복구를 담당하고, 다음 개선 회차는 테스트·리뷰 결과와 Task 정책으로 결정한다.
- 점유가 만료되면 기존 러너의 종료 또는 쓰기 권한 회수를 확인한다. 브랜치·PR 상태와 마지막 체크포인트가 일치할 때 새 러너가 재개한다. 상태가 불명확하면 보류한다. 오래된 러너의 결과 보고와 원격 쓰기는 현재 점유권 확인으로 차단한다.
- 모델 처리량/VRAM 사용률 등은 접근 가능한 사내 메트릭으로 측정한다. 측정 이전에 동시 실행 수 3을 성능 보장값으로 주장하지 않는다.
- 실패를 코드/모델/연결/검증/정책으로 분류해 재시도 여부를 코드가 결정한다.

## 6. 역할 분리

| 역할 | 기능 | 실행 범위 |
| --- | --- | --- |
| Director (Human) | 목표 선택, Task 승인, PR/배포 결정 | 사람만 |
| Planner | Task 분해, 의존성 및 Done Gate **제안** | 읽기/제안 |
| Orchestrator (Code) | Dispatch, lease, retry, quota, policy | 시스템 |
| Developer | 허용된 경로의 코드 편집/테스트 | 격리 Run |
| Tester | 테스트, 실패 재현과 보고 | 격리 Run |
| Reviewer | 독립 diff·설계·테스트 근거 리뷰 | 기본 읽기, 보고 |
| Researcher | 승인된 자료의 기술 조사·문서화 | 제한적 읽기 |

로컬 워크플로는 Issue 작성·검토, 구현, 테스트, 코드 리뷰, 선택적 아키텍처·디자인 검토와 최종 QA를 개별 Run으로 기록한다. 사람의 입력을 기다리는 Task는 슬롯을 반납하며, CLI는 해당 Task 버전에 묶인 결정을 남긴다. [단계별 검증과 개입 계약](staged-workflow.md)

## 7. 야간 Autonomous Control Loop

**Control Loop는 Agent CLI 내부 대화가 아니라 Studio Orchestrator가 소유한다.**

- **Night Scheduler**: 로컬 시간대, 승인된 Night Plan/Task Queue, 사내 서비스 capacity signal, 프로젝트/모델 quota를 조합해 신규 Run을 배정한다.
- **Run Supervisor**: 타임아웃, 종료, 중단·취소, lease, session isolation, checkpoint를 관리한다.
- **Quality Evaluator**: 고정 baseline, 필수 테스트, 독립 Reviewer, 개선·정체·회귀 및 예산을 비교하여 다음 Cycle 허용 여부를 결정한다.
- **Morning Brief Generator**: 실제 Run/Evidence에서 성공·미검증·차단·승인 대기를 요약한다.

**작은 Run을 이어 실행**하며, 영속 데이터베이스에 QualityCycle/NightPlan/Checkpoint를 저장한다. 모델 컨텍스트와 채팅 기록은 상태의 정본이 아니다. 야간에는 작업이 우선 서비스의 추론 요청을 방해하지 않도록 admission control과 throttling을 적용한다.

NVIDIA GPU는 DCGM/Prometheus 지표를 수집할 수 있지만, 실제 여유 용량은 LLM Gateway queue/latency/inflight/VRAM을 함께 고려해 결정한다. 메트릭이 없으면 실행 허용으로 추측하지 않는다.

상세: [Autonomous Night Shift](autonomous-night-shift.md) · [Continuous Quality Improvement](quality-improvement-loop.md)

## 8. MVP 배포 토폴로지

사내 단일 승인 서버(또는 개발 환경)에서 UI + API + PostgreSQL + Worker를 운영하고, Worker가 프로젝트별 격리된 Container를 생성한다. 승인된 사내 Git과 사내 LLM만 네트워크 허용한다. 외부 인터넷·개인 GitHub 연결은 기본 거부한다.

런타임 초기 단계에서는 백엔드 교체를 쉽게 하도록 **Agent Adapter API**를 먼저 고정하고, 성능 및 정책에 맞춰 Worker/Queue를 분리한다. 프로덕션 자동 배포는 별도 설계와 승인 대상이다.
