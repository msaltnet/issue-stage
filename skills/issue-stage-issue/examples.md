# Issue 본문 예시

가상 프로젝트의 예시다. 경로와 내용을 실제 저장소에 맞게 바꾼다.

일반 Issue: 결과가 하나이고 PR 하나로 검토할 수 있다. 제목 예: `빈 목록을 조회해도 오류가 나지 않게 한다`

```markdown
## Goal
빈 목록을 조회해도 오류가 발생하지 않게 한다.

## Scope
- src/item.py

## Acceptance Criteria
- AC-1: 빈 목록을 입력하면 빈 목록을 반환한다.
- AC-2: 항목이 있는 목록의 결과는 바뀌지 않는다.
```

Mission Issue: 여러 PR이 필요하다. 공개 API 변경처럼 민감한 결정을 본문에 명시하고 작업 분해는 적지 않는다. 제목 예: `검색 결과를 CSV로 내려받을 수 있게 한다`

```markdown
## Goal
사용자가 검색 결과를 CSV 파일로 내려받을 수 있다. 검색 조건을 바꾼 뒤 내려받으면 화면에 보이는 행과 같은 행이 파일에 들어 있다.

## Scope
- src/export.py
- src/api.py
- src/search.py

## Acceptance Criteria
- AC-1: 다운로드 API가 검색 조건에 맞는 행만 CSV로 반환한다.
- AC-2: 쉼표와 줄바꿈이 있는 값도 CSV로 읽으면 원래 값과 같다.
- AC-3: 검색 결과가 없으면 제목 행만 있는 파일을 반환한다.
- AC-4: 기존 검색 API의 응답은 바뀌지 않는다.

## Non-goals
- 엑셀 형식은 지원하지 않는다.
- 화면의 버튼은 만들지 않는다.

## Constraints
- 새 의존성을 추가하지 않는다.

## Decisions
- 공개 API에 `GET /export`를 추가한다. 검색 조건은 기존 검색 API와 같은 이름을 쓴다.
- 문자 인코딩은 UTF-8이다.
```
