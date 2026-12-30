# 이미 있는 Issue를 다듬을 때

[SKILL.md](SKILL.md)의 순서를 따르되 아래만 다르게 한다.

```bash
gh issue view <번호> --repo <호스트>/<소유자>/<저장소> --json title,body,labels,author,comments,url
```

- 작성자가 러너의 봇이면 고치지 않는다. `agent:delegated`가 있으면 러너가 만든 하위 Issue이므로 그대로 두고, 아니면 본인 계정으로 새로 등록하자고 제안한다.
- 5의 등록 확인은 아래 수정 확인으로 바꾸고, 6에서는 새로 만드는 대신 고친다.

```bash
gh api --hostname <호스트> -X PATCH repos/<소유자>/<저장소>/issues/<번호> -f title="$(cat <제목 파일>)" -F body=@<본문 파일> --jq .html_url
```

## `human:ready`가 없을 때

> 이 내용으로 Issue를 고칠까요? 고치기만 하고 실행은 시작하지 않습니다.

고친 뒤 SKILL.md의 7로 간다.

## `human:ready`가 이미 있을 때

> 이 Issue에는 `human:ready`가 있어 러너가 다음 주기에 수정을 읽습니다. 진행 중인 작업은 멈추고 새 승인이 필요합니다. Mission이면 하위 Issue도 멈춥니다. 이 내용으로 고칠까요?

고친 뒤 Issue를 다시 읽는다. 이미 있는 라벨을 또 붙여도 승인은 갱신되지 않는다. 아래 라벨은 **등록된 승인자만** 바꾼다. **라벨을 하나 바꿀 때마다 무엇을 왜 바꾸는지 알리고 따로 승인받는다.** 수정 확인은 라벨 변경의 승인이 아니다.

**`agent:blocked`가 없으면** 러너가 새 계획 댓글을 남기고 `agent:planned`로 바꾼다. **그 댓글이 올라온 뒤** 승인자가 읽고 `human:approved`를 붙인다. 이미 붙어 있으면 뗐다가 다시 붙인다. 계획보다 먼저 붙인 것은 인정되지 않는다.

> 새 계획은 <요약>입니다. `human:approved`를 붙이면 러너가 이 계획으로 진행합니다. 일반 Issue는 운영자가 자동 병합을 끄지 않았다면 사람의 확인 없이 기준 브랜치에 병합될 수 있습니다. 붙일까요?

**양식이나 허용 파일 오류로 `agent:blocked`가 됐으면** 본문을 고친 뒤 이 순서로 바꾼다.

1. `human:ready`를 뗀다. 러너가 Issue를 놓는다.
2. `agent:blocked`가 남아 있으면 뗀다.
3. `human:ready`를 다시 붙인다. 실행 승인이므로 SKILL.md 7의 질문으로 묻는다. Mission의 `human:mission`은 그대로 둔다.

다른 이유로 막혔으면 이유 댓글에 적힌 원인부터 사용자와 해결한다.

```bash
# 떼기
gh api --hostname <호스트> -X DELETE repos/<소유자>/<저장소>/issues/<번호>/labels/<라벨>
# 붙이기
echo '{"labels":["<라벨>"]}' | gh api --hostname <호스트> repos/<소유자>/<저장소>/issues/<번호>/labels --input -
```
