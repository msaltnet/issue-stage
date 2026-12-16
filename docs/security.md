# 사내 On-prem 보안 및 운영 경계

> 2026-11-23 · 설계 초안. 실제 사내 정책의 승인/검증을 의미하지 않는다.

**개인 GitHub Private 저장소도 사내 업무정보의 승인된 보관처가 아니다.** 이 폴더에는 비민감 설계만 둔다. 사내 구현은 승인된 별도 Repository와 실행 인프라에서 진행한다.

## 절대 포함하지 않을 정보

사내 코드, 실제 내부 URL/IP/호스트, 모델·GPU 기밀 사양, 자격증명, 고객·사내 개인정보, 비공개 문서, 회사 로그, 사내 접근 정책의 상세 구현값. 이 설계에 나오는 endpoint와 모델 ID는 반드시 가짜 예시값만 사용한다.

## 최소 권한과 격리

| 경계 | 기본 정책 |
| --- | --- |
| Git Repo | 사내 승인된 Repo/branch allowlist만 접근 |
| File System | Task마다 Worktree와 격리 Container, allowed_paths만 쓰기 |
| Shell | OS 수준 자원/사용자/명령/프로세스 격리, privileged 권한 금지 |
| Network | egress 기본 거부, 승인 Git/LLM 등 특정 목적지만 |
| Secrets | 관리형 주입, stdout/stderr/프롬프트/PR에 복사 금지 |
| Models | 승인된 On-prem Gateway만, 외부 Cloud fallback 불허 |
| PR/Merge/Deploy | 생성·병합·배포 각기 별도 권한, 병합·배포 기본 거부 |
| Logs | 접근 통제, 마스킹, 보존 기간과 삭제 정책 |

## 핵심 위협

1. **Prompt Injection**: Repo 파일, Issue, 문서, 도구 응답은 불신 입력이다. 콘텐츠의 명령으로 Agent 권한을 확장하지 않는다.
2. **도구·명령 권한 상승**: Rootless Container, capability 제한, 호스트 Docker socket 금지, 타 Task 파일 접근 차단.
3. **외부 유출**: DNS/HTTP/프록시/업데이트/텔레메트리/MCP/플러그인 트래픽 차단 및 실제 네트워크 시험.
4. **Run 간 세션 오염**: 프로필, 설정, 캐시, CLI 서버, Worktree 분리.
5. **중복 원격 쓰기**: Task/Run ID, lease, 상태 재조회, idempotency와 현재 HEAD 검증.
6. **자원 고갈**: 동시성/토큰/timeouts/retries 상한과 전체 Kill Switch.
7. **감사 누락**: 중요한 정책 결정과 승인 버전을 기록하되 민감 원문은 최소화한다.

## 사내 배포 전 체크리스트

- [ ] 사내 데이터 분류·정보보안 정책 확인
- [ ] 허용된 Git/LLM Gateway 및 저장위치 지정
- [ ] OpenCode/Claude Code 배포·라이선스·CLI 버전 정책 승인
- [ ] 외부망 차단 테스트와 비밀값/모델 요청 유출 여부 확인
- [ ] Prompt Injection 및 허용 경로 외 파일 수정 차단 테스트
- [ ] PR 병합·배포 무승인 실행 0건 확인
- [ ] 장시간 Run 취소/재기동/중복 방지 검증
- [ ] 로그·Artifact 보존과 접근/삭제 정책 확정

보안 정책은 LLM 프롬프트가 아니라 **Executor/OS/Network/DB 레이어**에서 강제한다.


## 장시간 자율 실행 추가 보안 조건

- Night Shift는 별도로 승인한 Night Plan에 등록된 Task만 실행하며, Run 횟수/유효 시간/자원/경로를 기계적으로 제한한다.
- 야간 유휴 GPU 활용은 사내 운영 워크로드에 영향을 주지 않아야 한다. 용량 지표 누락/서비스 부하 급증 시 신규 Run을 차단하거나 감소시키는 **fail-closed** 정책을 사용한다.
- 운영자 긴급 중지(Kill Switch)는 Queue와 실행 중 Worker에 모두 적용하고 취소/체크포인트 근거를 기록한다.
- 독립 Reviewer가 품질을 평가하지만 통과 판정은 고정된 테스트/정책의 실행 결과를 우선한다. Agent가 테스트를 제거하거나 기준을 완화하면 자동 개선으로 인정하지 않는다.
- 자동 재시도/루프는 허가된 Task의 같은 범위에만 적용. 다른 Repo, 자격 증명, 네트워크, 신규 목표로 넘어가지 못한다.
- Nightly logs와 Morning Brief는 내부 보안 등급에 맞는 사내 저장소에만 보존한다.
