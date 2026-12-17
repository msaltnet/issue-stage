# Security and Execution Boundaries

**Status: target policy · 2026-12-16**

## 저장소와 정보 분리

이 공개 저장소에는 **제품 설계와 비민감 가상 템플릿**을 보관한다. 비공개 코드·Issue·접속 정보, 모델·인프라의 민감한 사양, 자격증명, 사용자·고객 정보와 민감 로그는 승인된 위치에 보관한다.

운영자는 공개·비공개 Git 저장소, 관리형·자체 호스팅 CI 러너와 모델을 프로젝트 정책에 맞게 선택한다. 환경마다 데이터 공개 범위, 네트워크 규칙과 라이선스를 확인하고, 승인된 곳으로만 데이터를 전송한다.

## M1 드라이런의 입력

M1은 로컬 가상 스냅샷과 별도의 저장소 허용 목록을 읽고 판단 결과를 출력한다. 입력에 기록된 승인과 시각은 테스트 데이터다. 실제 실행을 허용하려면 승인된 시스템에서 사람의 승인을 확인하고 현재 Issue revision과 PR HEAD를 다시 읽어야 한다.

## 기본 실행 안전 조건

| 영역 | 기본 정책 |
| --- | --- |
| Repo/Issue | 명시적 Repo allowlist, 승인된 Issue revision만 |
| Git 쓰기 | 승인된 Scope 경로만, 격리 Branch/Worktree, 현재 HEAD 재조회 |
| CI Runner | 격리된 비특권 실행, 최소 파일/프로세스 권한, 자원·시간 제한 |
| 모델 호출 | 허용된 모델 제공자·게이트웨이만 사용. 대체 모델에도 같은 승인 적용 |
| 네트워크 | egress 기본 차단, 승인된 Git 호스트·CI·모델 등 필요한 목적지만 허용 |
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

CLI 실행 시 Gateway/Tool Calling/Streaming과 외부 요청, 자동 업데이트, 플러그인·MCP, 서비스 계정/라이선스 정책을 사전 검증한다. Claude Code가 선택한 OpenAI 호환 모델 API와 연결할 때도 실제 기능 호환성을 확인한다. 검증을 통과한 엔진을 활성화한다.

특히 무인 CI의 위험한 권한 우회 옵션은 사용하지 않는다. CI OS/Container/Network 정책을 최종 강제 수단으로 삼는다.

## 출시 전 필수 검증

- [ ] 환경별 Git 호스트·CI 러너·모델의 승인 및 데이터 경계 정의
- [ ] 비민감 샘플 프로젝트에서 네트워크·Tool·Secret 통제 확인
- [ ] 승인 없는 실행/범위 확대/병합/배포 거부 테스트
- [ ] 여러 프로젝트 병렬 중 Secret/Workspace 분리 및 중복 쓰기 방지 테스트
- [ ] AC/테스트/Check 우회와 Prompt Injection 방어 테스트
- [ ] Run 중단·재시도·PR HEAD 변경에서 안전한 보류 검증
- [ ] 로그·리포트·아티팩트의 접근 권한과 보존 기간 확인

보안과 호환성을 검증한 프로젝트에 자동 에이전트를 연결한다.
