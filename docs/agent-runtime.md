# OpenCode / Claude Code Runtime 설계

> 2026-11-23 · 설계 초안. CLI 연결 및 사내 Gateway 호환성은 아직 테스트하지 않았다.

## 목적

Studio는 코딩 에이전트 자체를 개발하지 않고 **OpenCode와 Claude Code CLI를 실행·감독하는 Control Plane**이다. 동일한 Task를 어떤 Engine에 배정하든 실행 상태와 결과물을 공통 규격으로 받는다.

~~~text
AgentAdapter
  validate(model_profile, permissions, environment) -> Readiness
  prepare(task_contract, isolated_workspace) -> Invocation
  start(invocation) -> RunHandle
  stream(run_handle) -> Event[]
  stop(run_handle, signal, grace_period) -> StopResult
  collect(run_handle) -> RunResult
~~~

RunResult에는 task_id, run_id, attempt, engine, engine_version, model_profile, exit_code, status, log_ref, workspace_ref, changed_files, commit_sha, test_evidence, error_class가 포함된다. 프로세스 종료 코드만으로 성공 판정하지 않고 diff·테스트·독립 검증 증거가 필요하다.

## OpenCode: On-prem 모델의 1차 후보

공식 문서: https://opencode.ai/docs/cli/ · https://opencode.ai/docs/models/

- 비대화형 CLI는 **opencode run**; 모델은 **--model provider/model**로 선택.
- 사내 OpenAI-compatible 모델 Gateway를 Custom Provider로 구성할 수 있다.
- **실제 모델의 tool calling, context 길이, 응답 형식**을 확인해야 한다.
- 공유 백그라운드 서버/전역 설정/세션이 Run 간 섞이지 않도록 CLI 버전별 standalone·격리 정책을 시험한다.
- 외부 Provider, 자동 발견, 플러그인, MCP 및 네트워크 권한을 사내 정책으로 제한한다.

공식 포맷을 활용한 **예시** 설정 (가짜 URL/모델 ID/컨텍스트 값; 실제로 사용하기 전 교체):

~~~json
{
  "$schema": "https://opencode.ai/config.json",
  "model": "local/coder",
  "providers": {
    "local": {
      "name": "Approved On-prem Gateway",
      "package": "@opencode/ai/providers/openai-compatible",
      "settings": {
        "baseURL": "https://approved-llm.internal.example/v1",
        "apiKey": "{env:STUDIO_LLM_TOKEN}"
      },
      "models": {
        "coder": {
          "modelID": "REPLACE_WITH_APPROVED_MODEL_ID",
          "capabilities": { "tools": true, "input": ["text"], "output": ["text"] },
          "limit": { "context": 32768, "output": 8192 }
        }
      }
    }
  }
}
~~~

~~~sh
# 오직 격리된 비민감 샘플 Workspace에서
opencode run --model local/coder "Explain the permitted sample repository"
~~~

## Claude Code: 검증 후 활성화

공식 문서:
- https://code.claude.com/docs/en/headless
- https://code.claude.com/docs/en/llm-gateway-connect
- https://code.claude.com/docs/en/llm-gateway-protocol
- https://code.claude.com/docs/en/network-config

- 비대화형 CLI는 **claude -p**, 구조화 출력을 위해 **--output-format json** 등을 검토한다.
- 모델 호출 경로는 **Claude Code가 지원하는 API 형식(예: Anthropic Messages 호환 Gateway)**이 필요하다. 일반 OpenAI-compatible URL을 그대로 사용 가능한 것으로 가정하지 않는다.
- Anthropic은 제3자 Gateway를 통한 비-Claude 모델 사용을 공식 지원하지 않는다고 명시한다. 기술·계약·사내 정책 적합성을 검증한다.
- LLM 호출 이외의 버전/진단/기타 네트워크 트래픽이 발생할 수 있어 **실제 차단망 패킷 검증**이 필수다.
- 사내 모델·망·인증과 호환되지 않으면 Claude Code Engine은 **Disabled**로 표시한다.

~~~sh
# Gateway/라이선스/권한 확인 이후, 샘플 Workspace에서만
claude -p "Explain the permitted sample repository" --output-format json
~~~

Gateway URL·인증값은 Secret Manager를 통해 주입한다. 무인 실행 시 Hook/MCP/Plugin 자동 로딩 및 프로젝트 신뢰 경계를 시험하고, 권한 우회 옵션은 금지한다.

## Role/Engine 정책

| 역할 | 1차 후보 | 대체 |
| --- | --- | --- |
| Planner | 승인된 사내 모델/OpenCode | 검증된 Claude Code |
| Developer | OpenCode | Claude Code |
| Tester | 격리된 실제 테스트 러너 + Agent 분석 | Claude Code |
| Reviewer | 개발 Run과 분리된 읽기 중심 OpenCode | Claude Code |
| Researcher | 허용 자료 + OpenCode | Claude Code |

Role과 Engine은 독립적이다. Project/Task의 도구·모델 정책을 통과한 조합만 할당한다.

## 필수 호환성 스모크 테스트

1. **라우팅**: 모델 요청이 사내 Gateway에만 도착하는가?
2. **네트워크**: 인터넷/비인가 도메인으로 데이터 전송 0건인가?
3. **Tool**: 읽기 → 편집 → 테스트 → 결과 취합이 가능한가?
4. **권한**: 허용 경로 외 쓰기/비밀 접근이 차단되는가?
5. **복구**: timeout/cancel/worker 종료 후 자식 프로세스가 정리되고 중복 PR이 없는가?
6. **호환성**: CLI 업데이트 시 구조화 출력·세션·모델 선택이 동일한가?
7. **성능**: 작업 완료율, 검증 통과율, 지연, Run당 토큰과 동시성은 얼마인가?

## 구현 순서

Mock Adapter → OpenCode 단일 Run → Claude Code 호환성 PoC → 공통 RunResult/Verifier → 프로젝트별 엔진 선택.

실제 구현은 shell 문자열 조합이 아닌 안전한 인자 배열로 실행하고, OS/Container가 Tool과 파일·네트워크 권한을 강제한다.

## 로컬 Git 후보 실행

`studio_runner --agent-config … --artifacts …`는 승인된 Issue와 로컬 Git 작업을 연결한다. OpenCode와 Claude Code 모두 개발 또는 리뷰 역할로 설정할 수 있다. 개발 CLI는 허용 파일의 수정 제안을 JSON으로 반환한다. 러너가 임시 Git 작업 공간에 반영해 커밋하고, 해당 커밋에서 복원한 파일을 테스트한다. 별도 CLI 세션이 같은 SHA의 diff를 독립 검토한다.

리뷰가 재작업을 요청하면 테스트를 통과한 후보 번들과 의견을 로컬에 기록한다. 다음 회차는 해당 후보에서 시작한다. 테스트 실패 후보는 승격하지 않으며 예산이 남으면 마지막으로 테스트를 통과한 후보 또는 고정 baseline을 사용한다. 테스트와 리뷰를 통과한 SHA만 `needs_review`의 최종 체크포인트가 된다.

실행 설정과 재현 절차는 [러너 검수 가이드](runner-validation.md)의 Git 후보 절을 참조한다. 실제 모델 호출과 사내 정책 검증은 모델·네트워크·비용 정책이 승인된 환경에서 진행한다.
