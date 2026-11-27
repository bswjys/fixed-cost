# 고정비용 가계부 💸

매달 숨만 쉬어도 나가는 돈 — **이자·대출, 보험, 통신·구독, 렌탈·할부, 생활·관리** — 을 한곳에 적어 두고
자동이체일 순서, 이번 달에 이미 나간 돈과 남은 돈, 만기 D-day까지 한눈에 보는 개인용 가계부예요.

- 앱 주소: https://bswjys.github.io/fixed-cost/
- 폰에서 사파리로 열고 **공유 → 홈 화면에 추가** 하면 앱처럼 쓸 수 있어요.
- 서버·로그인·실시간 공유 없이 **이 기기의 저장 공간(localStorage)에만** 저장돼요.

## 화면

| 파일 | 설명 |
| --- | --- |
| `downloads/fixed_cost/01_home_390.png` | 390px 홈 (요약·탭·목록) |
| `02_add_390.png` | 항목 추가 창 |
| `03_detail_390.png` | 항목 상세 |
| `04_tab_rent_390.png` | 렌탈·할부 탭 (탭별 합계·비중) |
| `05_summary_collapsed_390.png` | 요약 카드 접힘 |
| `06_empty_390.png` | 처음 열었을 때 (예시 없는 빈 상태) |
| `07_home_1280.png` | PC 화면 |

## 기능

### 1. 파트 탭
`전체` / `이자·대출` / `보험` / `통신·구독` / `렌탈·할부` / `생활·관리` / `기타` 기본 6개 파트.
탭을 누르면 그 파트 항목만 보이고, 상단 요약이 **선택한 파트의 월 합계·1년 환산·전체 대비 비중(%)** 으로 바뀌어요.
`더보기 → 파트 관리`에서 파트를 **추가·이름 변경·삭제**할 수 있어요(항목이 들어 있는 파트는 지울 수 없어요).

### 2. 자동이체일 순 정렬 · 이번 달 나간 돈 / 남은 돈
항목마다 자동이체일을 `1~31일` 또는 `말일`로 적어 두면 결제일 순으로 정렬돼요.
오늘 날짜를 기준으로 **이미 나간 돈**과 **남은 돈**(오늘 결제 포함)을 자동으로 나눠 보여줘요.
정렬은 `결제일 순`(기본) · `금액 높은 순` · `만기 임박 순` · `이름 순`.

### 3. 상단 요약 카드 (접기/펼치기)
- 월 고정비 총합 · 1년 환산 총합 · 전체 대비 비중
- 이번 달 **이미 나간 돈 / 남은 돈** 막대와 금액
- **파트별 막대 비율**과 파트별 금액·퍼센트
- 헤더를 누르면 접히고, 접힘 상태는 기억해요. (접히면 총액만 보여요)

### 4. 만기 D-day · 남은 개월 수
할부·렌탈·약정의 만기일을 적으면 `D-40`, `만기 6개월 남음`, `만기 19개월 남음`, `만기 12일 지남` 같은 배지가 붙어요.
60일 안으로 다가오면 주황색으로 강조돼요.

### 5. 항목 관리
항목명 · 파트 · 월 금액 · 자동이체일 · 결제 수단/계좌 · 만기일 · 메모.
목록 카드에서 **수정 / 삭제**를 바로 할 수 있고, 카드를 누르면 상세(1년 환산·만기일·메모)가 열려요.

### 6. 백업 / 복원
`더보기 → 백업 파일 내려받기`로 JSON 파일을 저장하고, `백업 파일로 복원하기`로 되살려요.
폰을 바꾸기 전에는 꼭 백업해 두세요. (`더보기 → 전체 비우기`도 있어요)

## 아이폰 화면 고정

- `<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">`
- 모든 `input`/`textarea`/`select` 글자 16px 이상 (입력할 때 화면이 확대되지 않음)
- `touch-action: manipulation`, `html, body { overflow-x: hidden; overflow-x: clip; overscroll-behavior-y: contain; -webkit-text-size-adjust: 100%; }`
- 시트를 열면 `body.modal-open`으로 배경을 고정하고, `.sheet`/`.sheet-body`는 `overflow-x: hidden; overscroll-behavior: contain; touch-action: pan-y;`
- 닫으면 원래 스크롤 위치로 돌아와요.

## 파일

```
index.html              화면
styles.css              토스 스타일 CSS
app.js                  계산·저장·렌더 (localStorage 키: fixedcost.v1)
sw.js                   오프라인 캐시 (fixed-cost-v1)
manifest.webmanifest    PWA 설정
icon.svg / icon-180/192/512.png   꽉 찬 사각형 아이콘
make_icons.py           아이콘 생성
test_app.py             자동 검증 (257개)
```

## 검증

```bash
LD_LIBRARY_PATH=/workspace/.browserlibs/lib python3 test_app.py
```

빈 상태 시작, 파트별 추가·합계·비중, 자동이체일 정렬, 나간 돈/남은 돈, 만기 남은 개월 수,
요약 접기/펼치기, 수정·삭제, JSON 백업/복원, 390/1280 가로 넘침 0, 시트 고정,
모든 입력 16px 이상, 콘솔 오류 0, 오프라인 실행을 확인해요.
