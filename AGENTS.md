# Issue Stage — Agent Instructions

이 파일의 범위는 Issue Stage 저장소 전체다. 데이터 접근, 승인, 보안에 관해서는 [보안 계약](docs/security.md)을 함께 적용한다.

## 무엇을 만드는가

- **Issue-first, PR-driven, CI-executed** 다중 프로젝트 개발 운영 시스템.
- 한 명의 Director가 목표·Scope·Acceptance Criteria·우선순위와 예산을 확정.
- 여러 프로젝트에서 독립 Issue를 병렬 실행하되 같은 Issue의 쓰기 실행은 하나만.
- 매 Execution 시작 전 최신 Issue/PR/CI/Docs를 재조회하여 다음 단계 한 개를 결정.
- 검증 가능한 테스트와 독립 리뷰를 통해 품질 확보; 보고서는 Issue/PR/Docs에 남긴다.

## Two operating scenarios

- **Issue Mode:** 이미 승인된 구체적 Issue를 구현하고 독립 Reviewer·UT/E2E/Docs 검증을 통과시켜, 사람의 정확한 SHA 승인 또는 위임된 병합 후 Done.
- **Mission Mode:** 목표·Scope·완료 조건을 구체화한 Mission Issue 하나로 여러 하위 Issue를 진행. **Design Gate는 등록된 승인자가 그 Issue에 `human:ready`와 `human:mission`을 붙이는 것**이며, 그 전에는 하위 Issue를 만들지 않는다. 하위 Issue는 Mission Scope와 운영자가 정한 `max_children` 안에서 에이전트가 제안하고 러너가 검증해 만든다. 에이전트가 직접 등록하지 않는다. 한 번의 긴 세션이 아니라 제한된 실행을 이어 가며 매번 전체 상태를 재평가한다.
- 하위 Issue의 결과는 Mission Issue의 작업 브랜치에만 모은다. Issue Mode와 같은 위임 조건을 만족할 때만 그 브랜치에 자동 병합한다. 통합 SHA는 별도로 전체 QA를 통과해야 하고, **기준 브랜치로 보내는 최종 승인·병합과 배포는 항상 사람이 한다.**
- [사용 시나리오](docs/use-cases.md), [실제 사용 가이드](docs/getting-started.md), [Mission 계약](docs/mission-mode.md).

## 구현 원칙

1. **읽을 문서 순서**: README.md → docs/use-cases.md → docs/getting-started.md → docs/mission-mode.md → docs/adr-001-issue-first.md → docs/architecture.md → docs/run-orchestration-contract.md → docs/quality-gates.md → docs/security.md → docs/roadmap.md.
2. 기존 SQLite Runner, 자체 Adapter 서비스, DB/API/웹 Dashboard를 초기 필수 구성으로 되돌리지 않는다. 필요성을 실측/문서화한 경우에만 별도 설계 변경 제안.
3. 실행 계획이나 Agent 판단은 사람의 승인/권한을 만들지 못한다. 운영자가 `auto_approve`·`auto_merge`로 위임한 범위 안에서 사람 확인이 필요한지는 Agent가 판단하고, 불확실하면 사람에게 묻는다. Issue revision·Repo·브랜치·허용 경로를 매 실행 검증한다.
4. Issue/PR/Docs와 CI의 실제 정보만 사실로 취급한다. 검증되지 않은 모델 설명, 실행 횟수, 리뷰 코멘트만으로 Done 선언 금지.
5. Done Gate를 우회하기 위해 테스트·정적 검사·커버리지 기준·승인 조건을 약화하지 않는다. 정당한 변경은 사람의 명시적 승인 필요.
6. 프로젝트별 Workspace/Process/Secret/네트워크를 격리하고, 전체 동시성·모델·CI 자원 상한 및 emergency stop을 존중한다.
7. 비공개 소스·Issue·URL, 자격증명, 민감한 로그는 지정된 접근 경계 안에 보관한다. 본 저장소는 **공개 가능한 비민감 설계와 가상 샘플만** 다룬다.
8. 새 기능은 작은 PR, 정해진 수락 조건, 자동 테스트, 실제 검증 범위/한계 명시를 포함한다. 변경 범위는 Issue Stage 저장소로 제한한다.
9. PR 병합은 정확한 대상 버전의 인간 승인 후에 수행한다. 예외로 러너는 [위임된 병합 조건](docs/quality-gates.md#위임된-병합)을 모두 만족하는 PR을 병합할 수 있다. 프로덕션 배포는 항상 별도 인간 승인이 필요하다.

## 현재 기준선

현재 기준선은 설계, 템플릿, M1 읽기 전용 CLI, M2 모의 실행이다. GHES 폴링 러너는 가상 GitHub와 로컬 Docker로 검증했다. Mission Issue는 가상 GitHub와 실제 Git으로만 검증했다. 둘 다 실제 GHES와 모델에서는 확인 전이다.
