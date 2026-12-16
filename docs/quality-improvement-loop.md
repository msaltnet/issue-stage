# Continuous Quality Improvement Loop

> Draft · 2026-11-23 · 사내 LLM 및 실환경 테스트 이전 설계

## 핵심 질문

**'Agent가 밤새 오래 작업했다'와 '품질이 실제 좋아졌다'를 어떻게 구분할 것인가?**

LLM의 자기 확신, 코드 변경 줄 수, 대화 길이, 반복 횟수는 품질의 근거가 아니다. 품질 목표를 **사전에 정의**하고, 이전에 측정한 baseline을 고정한 상태에서 재현 가능한 검증 결과를 비교한다.

## 1. Outcome → Measurable Quality Target

Planner가 다음 항목을 초안으로 만들고 Director가 목적·범위·완료 조건을 확정한다. 실행 한도는 프로젝트 정책에서 가져온다.

- **Outcome**: 사용자에게 필요한 기능/버그 수정/신뢰성 목표.
- **Scope**: 변경 가능한 파일/모듈, 금지된 동작.
- **Acceptance Criteria**: 반드시 통과해야 할 테스트/실행 결과.
- **Quality Dimensions**: 회귀 테스트, 실패 케이스 재현, 정적 분석, 보안 위반, 성능 기준, 유지보수 위험 등 해당 Task에 의미 있는 기준.
- **Fixed Baseline**: 변경 전 SHA + 테스트 세트와 실행 환경 버전의 digest.
- **Budget**: 최대 Cycle, Run 시도, wall time, 가용 컴퓨트, 프로젝트별 동시성.
- **Stop Conditions**: 목표 달성, 품질 악화, 측정 불가능, 정체, 예산 소진, 승인 범위 초과.

제품 계획에서는 누적 토큰 사용량으로 개선을 종료하지 않는다. 사용량은 기록하며, 개별 호출과 운영 인프라의 실제 한도에 맞춰 Run을 나눈다. 측정 수치는 프로젝트별로 설정한다. 막연히 '완성도 95%' 같은 합성 점수만으로 성공을 선언하지 않는다.

## 2. 독립적인 실행 역할

~~~mermaid
flowchart LR
  B[Fixed baseline + task spec] --> D[Developer Agent]
  D --> T[Deterministic CI/Tester]
  T --> R[Independent Reviewer]
  R --> E[Quality Evaluator in code]
  E -->|improving + within limits| D
  E -->|target met| C[Candidate / Needs Review]
  E -->|regression, stagnation, policy or budget| S[Stop / Blocked]
~~~

- **Developer**: 수정안 제시/구현. 자기 평가만으로 승격 불가.
- **Tester**: 재현 가능한 빌드, 유닛/통합 테스트, Lint/SAST/정적 분석. 독립된 실제 명령 결과를 정본으로 기록.
- **Reviewer**: 새 컨텍스트와 제한된 Repo 권한으로 diff와 위험/요구사항을 평가. Development Agent의 요약을 사실로 받아들이지 않음.
- **Quality Evaluator (deterministic code)**: 측정 지표, regression 여부, acceptance criteria, 예산, 최신 SHA를 비교해 진행/중단 결론을 내림.
- **Director (Human)**: 요건 변경, 위험 수용, PR 병합·배포, 계획 범위 확장 승인.

LLM 평가가 필요하면 평가 기준표/출처·반례·불확실성을 기록하고 **독립 Reviewer 의견과 실제 테스트를 구분하여 표시**한다.

## 3. 품질 개선 사이클

1. **Baseline**: 동일한 환경에서 시작 SHA의 테스트/분석 결과 수집. 원래 실패한 테스트, flaky 여부 기록.
2. **Select**: 승인된 Task 범위에서 가장 가치 높은 실패/리스크 한 건을 선택. 모호하면 사람에게 질문으로 보류.
3. **Implement**: 새 격리 Run에서 변경. 변경 파일 allowlist 검사.
4. **Verify**: 먼저 빠른 테스트 → 관련 통합 테스트 → 전체 필수 Gate 순으로 실행.
5. **Review**: 별도 Reviewer가 코드 diff, 보안·아키텍처 영향, 요구사항 충족 검토.
6. **Evaluate**: 고정된 기준의 개선/퇴행을 코드로 판단. 실패한 후보는 직전 검증 SHA로 복구하거나 별도 실험 브랜치로 격리.
7. **Checkpoint**: 실제 검증된 SHA, 재현 가능한 결과, 남은 자원 한도와 다음 권장 조치 기록.
8. **Continue or stop**: 허용 범위·예산·개선 조건이 모두 만족할 때만 다음 Cycle을 시작.

## 4. 품질 기준의 예시

| 대상 | 재현 가능한 지표 | 회귀 금지 조건 |
| --- | --- | --- |
| 버그 수정 | 해당 실패 재현 테스트가 통과 | 기존 필수 테스트 실패 증가 없음 |
| 테스트 안정화 | 재현 실패율/Flaky 반복 실행 결과 | 테스트 삭제·비활성화로 통과 처리 금지 |
| 성능 개선 | 고정된 데이터/환경의 p50/p95 및 자원 사용 | 기능·정확성 저하 없음 |
| 보안 개선 | 정적 분석/정책 스캐너 위반 감소 | 권한 확대·검사 우회 없음 |
| 리팩터링 | 기존 동작 회귀 없음, 복잡도/중복 개선 근거 | 의미 없는 대규모 변경 금지 |
| 문서 개선 | 링크 검사, 명세 일치성, 예제 실행 | 중요한 경고/제약 누락 없음 |

**Anti-Gaming**: Agent가 테스트·Lint 규칙·평가기준을 삭제하거나 완화하여 점수를 올리는 작업은 기본 실패다. 불가피한 기준 변경은 별도 승인 대상이다.

## 5. 자동 중단 정책

동일 Task의 수정/평가 과정은 다음 중 하나에서 중단한다.

- Done Gate 및 지정한 필수 평가 통과 → **Needs Review** (자동 병합 아님).
- 새 Cycle에서 품질이 하락 또는 정책 위반 → **Stop/Blocked**, 원인·증거 남김.
- 연속으로 개선되지 않거나 같은 실패 반복 → **Stagnated**, 추가 실행 대신 사람 질문.
- 사용 가능 Run 수, wall time, 컴퓨트 또는 Night Window 소진 → **Budget Exhausted/Paused**.
- 시작 SHA/요건/승인 버전이 바뀜 → **Rebaseline/Approval Required**.
- 필요한 검증이 불가능하거나 평가 데이터가 신뢰 불가 → **Needs Input**.

Cycle 수, 재시도 제한, 정체 판단 기준은 프로젝트별 configurable이며, 서버 기본값은 제한적으로 시작한다. 실패 시 무제한 '다시 해봐'를 금지한다.

## 6. 재작업과 후보 Artifact

- Development Branch에는 실험 이력이 남아도 되지만 **Morning Review에 제시하는 Candidate는 마지막으로 검증된 SHA**이다.
- Reviewer가 요구조건을 만족하지 않는다고 판단하면 그 근거와 수정 제안을 다음 Cycle의 입력으로만 전달한다.
- Task Scope 밖의 문제 발견 시 **Backlog Proposal**만 작성하고 자동 생성·실행하지 않는다.
- 새 Agent 세션에는 모든 과거 대화를 주입하지 않는다. 고정 Task Contract + 최신 검증 SHA + 실패 근거 + 다음 Run 목적만 전달한다.

## 7. 관측 및 Morning Brief 연결

필수 품질 증거:
- 시작 baseline SHA, 최종 후보 SHA, 실행 환경 식별자와 테스트 세트 digest.
- 개선 전/후 측정 지표, 통과/실패/미실행 테스트, 검증되지 않은 추정.
- 사용한 Cycle/Run 수, 모델·엔진, 지연, 사용량.
- Reviewer의 미해결 위험, scope 경계, 변경 목적.
- 추가 승인 필요 여부와 현재 막힌 질문.

아침 보고는 'n회 수정'보다 **무엇이 검증 가능하게 개선되었는가**를 먼저 보여준다.

## 8. PoC 수락 기준

- 고정 baseline에서 실패하는 샘플 테스트를 수정하여 검증된 성공 SHA 생성.
- 시험용 의도적 regression을 Reviewer/CI가 감지하여 중단.
- 동일 실패 무한 루프가 Cycle/예산/정체 기준으로 중단.
- 검증 조건을 삭제해 점수를 올리려는 변조가 차단.
- 멈춘 Run 재기동 후 마지막 검증 SHA와 승인 범위를 복원.
- 산출물의 병합·배포는 인간 승인 없이 수행되지 않음.

**완성도는 자기 평가 점수가 아니라, 독립적인 근거가 축적되는 방향으로 높인다.**
