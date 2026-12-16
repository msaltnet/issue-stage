# Issue Stage — Agent Instructions

이 파일의 범위는 Issue Stage 저장소 전체다. 데이터 접근, 승인, 보안에 관해서는 [보안 계약](docs/security.md)을 함께 적용한다.

## 무엇을 만드는가

- **Issue-first, PR-driven, CI-executed** 다중 프로젝트 개발 운영 시스템.
- 한 명의 Director가 목표·Scope·Acceptance Criteria·우선순위와 예산을 확정.
- 여러 프로젝트에서 독립 Issue를 병렬 실행하되 같은 Issue의 쓰기 실행은 하나만.
- 매 Execution 시작 전 최신 Issue/PR/CI/Docs를 재조회하여 다음 단계 한 개를 결정.
- 검증 가능한 테스트와 독립 리뷰를 통해 품질 확보; 보고서는 Issue/PR/Docs에 남긴다.

## 구현 원칙

1. **읽을 문서 순서**: README.md → docs/adr-001-issue-first.md → docs/architecture.md → docs/run-orchestration-contract.md → docs/quality-gates.md → docs/security.md → docs/roadmap.md.
2. 기존 SQLite Runner, 자체 Adapter 서비스, DB/API/웹 Dashboard를 초기 필수 구성으로 되돌리지 않는다. 필요성을 실측/문서화한 경우에만 별도 설계 변경 제안.
3. 실행 계획이나 Agent 판단은 사람의 승인/권한을 만들지 못한다. Issue revision·Repo·브랜치·허용 경로를 매 실행 검증한다.
4. Issue/PR/Docs와 CI의 실제 정보만 사실로 취급한다. 검증되지 않은 모델 설명, 실행 횟수, 리뷰 코멘트만으로 Done 선언 금지.
5. Done Gate를 우회하기 위해 테스트·정적 검사·커버리지 기준·승인 조건을 약화하지 않는다. 정당한 변경은 사람의 명시적 승인 필요.
6. 프로젝트별 Workspace/Process/Secret/네트워크를 격리하고, 전체 동시성·모델/GPU 자원 상한 및 emergency stop을 존중한다.
7. 회사 기밀/내부 URL/소스/키/실제 로그를 개인 GitHub로 복사하지 않는다. 본 저장소는 **공개 가능한 비민감 설계와 가상 샘플만** 다룬다.
8. 새 기능은 작은 PR, 정해진 수락 조건, 자동 테스트, 실제 검증 범위/한계 명시를 포함한다. 변경 범위는 Issue Stage 저장소로 제한한다.
9. PR 병합/프로덕션 배포는 정확한 대상 버전의 별도 인간 승인 전까지 수행하지 않는다.

## 현재 기준선

현재 기준선은 설계와 템플릿이다. Orchestrator 코드와 실제 CI 연결은 구현 전이다.
