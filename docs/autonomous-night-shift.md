# Autonomous Night Shift — 야간 자율 운영 설계

> Draft · 2026-11-23 · 사내 On-prem LLM 기반 장시간 비동기 운영 / 실환경 미검증

## 1. 핵심 목표

Director는 낮에 **Outcome, 우선순위, 품질 기준, 승인된 작업 범위**를 설정한다. Studio는 승인된 Task의 개발·검증·반복 개선을 야간의 **여유 있는 사내 LLM/GPU 용량**에 따라 자율 스케줄링한다. 아침에는 실행 결과와 검토가 필요한 결정만 요약한다.

**야간 작업의 목적은 GPU 가동률 극대화가 아니라, 허용된 여유 자원으로 검증된 산출물의 완성도를 높이는 것**이다.

- 새 프로젝트/Task를 스스로 채택하거나 범위를 확장하지 않는다.
- 개선 반복은 승인된 Task 목표·경로·예산 내에서만 수행한다.
- PR 병합, 배포, 사내 데이터 외부 송신은 항상 별도 승인 대상이다.
- 사용자가 일일이 Agent를 깨우거나 장시간 CLI 세션을 지켜볼 필요가 없도록 한다.
- 우선 업무와 GPU/모델 사용자에게 피해를 주지 않도록 **best-effort, 선점 가능한 저우선순위 워크로드**를 지향한다.

## 2. 핵심 개념

| 개념 | 정의 |
| --- | --- |
| **Night Plan** | Director가 승인한 야간 실행 대상 Task의 목록, 목표, 평가 기준, 정책, 최대 자원/시도 예산 |
| **Night Window** | 명시적 시간대와 운영 요일을 가진 실행 허용 구간. 예: Asia/Seoul 기준 22:00~07:00 (예시값) |
| **Capacity Signal** | 사내 LLM 서비스의 대기열, 현재 부하, 메모리/VRAM 여유, 지연, 정책 우선순위 |
| **Quality Cycle** | Implement → Check → Independent Review → Improvement Decision을 반복하는 **제한된** 개선 시도 |
| **Checkpoint** | Run 사이 복구 가능한 상태: Task/Attempt, 현재 commit SHA, 변경 이력, 실패/테스트 근거, 다음 제안 |
| **Morning Brief** | 실제 결과, 전후 비교, 실패/차단 요인, 승인 요청, 자원 사용량을 요약한 보고서 |

### 두 종류의 루프

1. **Scheduler Loop (Night Shift):** 승인된 Task Queue 중 지금 실행 가능한 작업을 선택하여 Worker에 배정하고 상태를 감시한다.
2. **Quality Improvement Loop (Task):** 동일 Task의 목표와 평가 기준에 대해 수정 → 검증 → 평가 → 필요 시 새로운 Run을 반복한다.

Scheduler는 **코드 기반의 유한 상태 머신**으로 구현한다. Planner, Developer, Tester, Reviewer는 OpenCode 또는 검증된 Claude Code를 독립적인 실행 단위로 호출할 수 있다.

## 3. 자율 실행 사이클

~~~mermaid
flowchart TB
  H[Director: goal + constraints + approval] --> PLAN[Night Plan / Approved Task Pool]
  CLOCK[Night Window] --> GATE{Policy + available capacity?}
  PLAN --> GATE
  GATE -->|no| WAIT[Wait / no new Run]
  GATE -->|yes| PICK[Dispatch ready Task]
  PICK --> IMP[Developer Run: implement]
  IMP --> TEST[Deterministic checks + Tester]
  TEST --> REV[Independent Reviewer]
  REV --> EVAL{Verified improvement + gates?}
  EVAL -->|regression / policy breach| STOP[Stop + preserve evidence]
  EVAL -->|fixable within budget| NEXT[Checkpoint + next bounded Run]
  NEXT --> GATE
  EVAL -->|quality target met| READY[Needs Review / candidate artifact]
  EVAL -->|stagnation / exhausted| STOP
  STOP --> BRIEF[Morning Brief]
  READY --> BRIEF
  BRIEF --> HUMAN[Director review / approvals]
~~~

한 Agent 세션을 8시간 동안 붙잡는 대신 **유한 Run + 영속 Checkpoint + 다음 Run**을 사용한다. 각 Run은 제한 시간·토큰·동시성·명령/파일 범위가 있고, 매번 새로운 세션을 시작해도 상태를 복원할 수 있다. 모델 컨텍스트는 장기 상태의 정본이 아니다.

### 예시: 샘플 프로젝트 품질 향상

Goal: '허용된 모듈의 릴리스 차단 오류 수정 및 회귀 테스트 안정화'

- 첫 Run: baseline 빌드·테스트·실패 목록 측정 (가능하면 읽기 전용).
- 다음 Run: 실패 원인을 좁혀 코드 및 테스트 수정.
- 별도 테스트 러너: 동일 환경에서 재현 가능한 빌드/테스트 검사.
- 독립 Reviewer: 범위 이탈, 보안, 회귀, 요구조건 누락 검사.
- 검증으로 식별된 **같은 Task 범위 내**의 추가 개선만 시도.
- 품질 기준 통과 또는 예산/시간 소진 시 새 실행 없이 검토 대기/차단으로 종료.

## 4. Night Window와 GPU-aware 스케줄링

야간 예시: 사용자가 설정한 회사 현지 시간대 'Asia/Seoul'의 22:00~07:00. **환경별 설정이며 고정 운영 정책이 아니다.**

- **정책 게이트**: 사내 승인된 야간 실행 여부, maintenance window, 팀별 quota, 프로젝트 우선순위, 사람의 승인.
- **사용량 게이트**: LLM 서버의 실시간 요청 대기열/활성 추론, GPU 메모리/VRAM, GPU 활용률, 요청 지연/오류율. 자원 지표는 단독으로 판단하지 않고 모델 서버의 서비스 지표와 결합한다.
- **Admission Control**: 신규 Run과 LLM 요청은 여유 용량이 확인될 때만 등록, 프로젝트/엔진/모델별 동시 요청 상한 설정.
- **Dynamic Throttling**: 중요 업무 부하가 증가하면 신규 Run 중단, 재시도 지연, 진행 중 Run에 **협조적 중지/체크포인트** 요청.
- **Preemption**: GPU 요청을 강제로 임의 중단하는 대신 안전한 요청 단위에서 멈추고, 계속되는 모델 추론은 Gateway의 취소 지원 여부를 검증한다.
- **Daytime Handoff**: 야간 윈도우 종료 후 신규 작업 시작 금지; 가동 중 작업은 짧은 grace period 후 checkpoint/취소 정책대로 마무리하고, 사람의 승인 요청은 남긴다.
- **Fail Closed**: Capacity 지표가 수집되지 않으면 '야간이니 충분하다'고 가정하지 않고 보수적으로 동시성을 줄이거나 새 Run을 중단한다.

NVIDIA 환경에서는 **DCGM Exporter → Prometheus**로 GPU 지표를 관측할 수 있다. 다만 이것은 전체 LLM 서비스 용량을 직접 보장하지 않으며, Gateway의 inflight requests/queue/latency와 함께 판단해야 한다.

## 5. 영속 실행과 장애 복구

### 최소 저장 항목

- NightPlan: id, timezone, windows, enabled, approved_task_ids, execution_grants, project_priority, budgets, pause_policy.
- Task: objective, scope, acceptance_criteria, fixed_baseline, current_status, done_gate.
- QualityCycle: cycle_index, based_on_commit, candidate_commit, evidence_refs, independent_review_result, next_action, stop_reason.
- Run: engine, model, attempt, worker lease, logs, start/end, limits, resource counters, workspace_ref.
- Checkpoint: accepted commit SHA, unmerged diff hash, latest verified test result, blocker, remaining budget, last successful operation.
- MorningBrief: nightly window id, per-project outcomes, improvements, regressions, pending approvals, resource consumption, blocked actions.

Checkpoint와 Artifact는 사용자/프로젝트 보안 등급에 맞는 **사내 승인 스토리지**에서만 보존한다. Chat session이나 stdout 한 곳에만 의존하지 않는다.

### 실패 분류

- transient: Gateway 일시 오류, Worker 재시작. 상태 readback 뒤 제한적 재시도 가능.
- validation: 테스트/품질 기준 실패. 수정 가능한 범위에서만 추가 개선.
- structural: 허용 범위 이탈, 반복 정체, 입력 모순/모델 도구 미지원. 차단 처리 후 사용자 판단 요청.
- critical: 비인가 네트워크 접속·비밀 읽기·정책 우회. 즉시 중단, 해당 Night Plan 비활성화 및 감사 기록.

### Kill Switch / Hold

- 전체 Night Shift 중지, 특정 프로젝트 일시중지, Task Run 취소.
- 이미 실행 중인 프로세스/자식 프로세스·세션 종료 확인.
- 상황 해소 후 별도 승인된 계획만 재시작.
- 새 Run이 시작되지 않아도 지난 결과·리뷰 대기·체크포인트는 유지.

## 6. Morning Brief

~~~text
NIGHT SHIFT — 개념 예시 (실제 데이터 아님)
Projects           3
Tasks attempted    5
Verified progress  3
Blocked            1
Needs Review       2
Improvement cycles 9
Capacity throttles 4

Project A — 정적 분석 오류 7건 → 2건 / 회귀 테스트 통과
Project B — 테스트 재현 실패로 중단 / 원인·로그 확인 필요
Project C — 리팩터링 후보 2건 생성 / PR 병합은 대기

Director actions:
1) Project A 후보 commit 리뷰 / 승인 또는 재작업
2) Project C 변경 범위 리뷰
3) Project B 재현 환경 보완 여부 결정
~~~

요약은 **실제 측정값과 Artifact에 링크되어야 하고**, 'AI가 완성했다고 주장함'은 검증 완료로 표시하지 않는다. 보고 방식은 사내 보안 승인된 Dashboard 우선, 알림은 opt-in.

## 7. 안전한 기본값

- 첫 버전: 1개 승인된 Task / 1개 프로젝트 / 야간 Run 소수 / 실행 시간과 개선 반복 상한.
- 첫 실제 개선 루프는 비민감 샘플 Repo에서 수동 시작과 야간 자동 시작을 각각 검증.
- **즉시 병합/배포하지 않고** 코드 diff/PR 후보와 검증 근거만 준비.
- 잠재적 Scope Creep 발생 시 Planner는 새 Task를 **제안만** 하고 다음 날 사람에게 판단 요청.
- 여러 Agent가 자기 평가만 반복해 '품질 향상'으로 판단하지 않도록 독립 검증과 고정 baseline을 사용.

## 8. 관련 문서

- [Quality Improvement Loop](quality-improvement-loop.md): 품질 목표와 루프 종료 조건
- [Task Contract](task-contract.md): Run 승인과 Artifact 버전 관리
- [Security](security.md): 회사 정책·외부 유출·취소/중단
- [Roadmap](roadmap.md): MVP에서 Night Shift 검증 기준
