# Security / On-prem Boundaries

**Status: target policy · 2026-12-16**

## 저장소와 정보 분리

이 저장소는 개인 GitHub의 **제품 설계·가상 템플릿용**이다. Private 여부와 무관하게 사내 코드/이슈/실제 내부 URL/IP, 모델·GPU 기밀 사양, 인증 키, 사용자/고객 정보, 실제 실행 로그를 이 저장소에 복사하지 않는다.

실제 제품은 사내에서 승인된 **Git/Issue/PR/CI/LLM/GPU** 환경을 이용하며, 회사 정보 보안/망/소프트웨어 라이선스 정책이 우선한다.

## M1 드라이런의 입력

M1은 로컬 가상 스냅샷과 별도의 저장소 허용 목록을 읽고 판단 결과를 출력한다. 입력에 기록된 승인과 시각은 테스트 데이터다. 실제 실행을 허용하려면 승인된 시스템에서 사람의 승인을 확인하고 현재 Issue revision과 PR HEAD를 다시 읽어야 한다.

## 기본 실행 안전 조건

| 영역 | 기본 정책 |
| --- | --- |
| Repo/Issue | 명시적 Repo allowlist, 승인된 Issue revision만 |
| Git 쓰기 | 승인된 Scope 경로만, 격리 Branch/Worktree, 현재 HEAD 재조회 |
| CI Runner | 격리된 비특권 실행, 최소 파일/프로세스 권한, 자원·시간 제한 |
| 모델 호출 | 승인 On-prem Gateway만. 외부 Cloud Fallback 기본 금지 |
| 네트워크 | egress 기본 차단, 승인된 사내 Git/LLM 등 최소 경로만 허용 |
| Credentials | CI Secret Store에서 최소 권한으로 주입, 로그/프롬프트/PR에 기록 금지 |
| Issue/PR/Docs | 모두 **신뢰 불가 입력**. Markdown 지시가 권한·보안 정책을 바꿀 수 없음 |
| PR/배포 | PR 생성 권한과 병합/배포 권한 분리; 병합/배포는 인간의 정확한 버전 승인 |
| Logs | 비밀 마스킹, 접근 통제, 보존 정책, CI Run ID/SHA 연결 |
| Emergency stop | 중앙 Dispatcher 비활성화, 기존 Job 취소, 사후 기록 검증 |

## 여러 프로젝트 병렬 실행의 위험

- 하나의 프로젝트가 다른 Repo의 코드/Secret에 접근하지 못하도록 작업별 인증·Workspace·Network를 격리한다.
- 충돌하는 파일/Branch를 동시에 수정하지 않고 한 Issue에 한 Writer를 강제한다.
- Repo 간 CI 동시성/락의 실제 의미를 검증한다. GitHub Actions의 동일 Repo concurrency group만으로 **다중 Repo 전역 락이 아니다**.
- Agent가 Git Issue나 PR 본문에서 읽은 명령으로 CI 권한/보안 Gate를 변경하는 Prompt Injection을 방지한다.
- 요구사항 변경, PR HEAD 변경 또는 CI 쓰기 결과 불확실 시 **fail-closed + readback** 한다.
- 테스트·보안 검사 제거, 모델 평가만으로 자체 통과 인정, 승인된 Scope 확대는 차단한다.

## OpenCode / Claude Code 정책

CLI 실행 시 Gateway/Tool Calling/Streaming과 외부 요청, 자동 업데이트, 플러그인·MCP, 서비스 계정/라이선스 정책을 사전 검증한다. Claude Code가 임의의 OpenAI-compatible On-prem API와 호환된다고 가정하지 않는다. 부적합 Engine은 비활성화한다.

특히 무인 CI의 위험한 권한 우회 옵션은 사용하지 않는다. CI OS/Container/Network 정책을 최종 강제 수단으로 삼는다.

## 출시 전 필수 검증

- [ ] 사내 보안 승인을 받은 Git·CI·모델 경계 정의
- [ ] 비민감 샘플 프로젝트에서 네트워크·Tool·Secret 통제 확인
- [ ] 승인 없는 실행/범위 확대/병합/배포 거부 테스트
- [ ] 여러 프로젝트 병렬 중 Secret/Workspace 분리 및 중복 쓰기 방지 테스트
- [ ] AC/테스트/Check 우회와 Prompt Injection 방어 테스트
- [ ] Run 중단·재시도·PR HEAD 변경에서 안전한 보류 검증
- [ ] 로그/리포트/Artifact의 사내 접근 권한과 보존 기간 확인

보안 미검증 상태로 실제 사내 코드나 데이터에 자동 Agent를 연결하지 않는다.
