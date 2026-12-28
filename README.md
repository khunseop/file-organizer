# file-organizer

폴더 안의 파일을 규칙에 따라 하위 폴더로 정리하는 tkinter GUI입니다. 외부 패키지 없이 Python 표준 라이브러리만 사용합니다.

## 기능

- 규칙(규칙명 + 파일명 키워드 / 확장자, `|`로 구분, 대소문자 무시)을 추가·수정·삭제하고 ▲▼로 우선순위 조정
- 위에서부터 처음 맞는 규칙을 적용하고, 어느 규칙에도 맞지 않으면 항상 마지막에 고정된 `미분류`로 이동
- 규칙별 날짜 폴더: `Y`=일별(`규칙명/YYYY-MM-DD_규칙명`), `M`=월별(`규칙명/YYYY-MM`), `N`=없음 (수정일 기준)
- 규칙과 설정은 `rules.json`에 자동 저장 (없으면 `미분류` 규칙만 있는 상태로 시작)
- 미리보기로 확인한 뒤 실행, 결과는 화면과 `logs/YYYYMMDD.txt`에 기록
- 옵션: 폴더도 이동, 오늘 수정한 파일 제외
- 같은 이름이 있으면 `이름 (1).확장자`처럼 번호를 붙여 덮어쓰지 않음

## 실행 방법

```bash
python file_organizer.py
```

## 빌드 (단일 실행 파일)

```bash
pip install pyinstaller
pyinstaller --onefile --noconsole --name FileOrganizer file_organizer.py
```

`dist/FileOrganizer`(Windows는 `dist/FileOrganizer.exe`)가 만들어집니다. `rules.json`과 `logs/`는 실행 파일과 같은 폴더에 생깁니다.
