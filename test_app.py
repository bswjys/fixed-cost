#!/usr/bin/env python3
"""고정비용 가계부 · 자동 검증

    LD_LIBRARY_PATH=/workspace/.browserlibs/lib python3 test_app.py

검증 항목
  · PWA 자원(manifest·sw·꽉 찬 사각형 아이콘 180/192/512)과 첫 화면
  · 예시 없이 깔끔한 빈 상태로 시작 · 첫 실행에 저장하지 않음
  · 상단 요약 카드: 월 총합 · 1년 환산 · 전체 대비 비중 · 이미 나간 돈/남은 돈 · 파트별 막대
  · 요약 카드 접기/펼치기 · 접힘 상태 localStorage 기억
  · 파트 탭(전체/이자·대출/보험/통신·구독/렌탈·할부/생활·관리/기타) 필터 · 탭별 합계·비중
  · 자동이체일 순 정렬(말일·날짜 미정 포함) · 금액/만기/이름 정렬
  · 오늘 기준 이미 나간 돈 vs 남은 돈(오늘 결제 포함) 계산
  · 만기 D-day · 남은 개월 수 배지 · 지난 만기
  · 항목 추가(빠른 선택·콤마·말일/날짜 모름/1~31 검증) · 카드에서 수정·삭제
  · 커스텀 파트 추가(폼 안)·이름 변경·삭제(항목 있으면 막힘)
  · JSON 백업 내려받기 / 복원(합치기·덮어쓰기) / 잘못된 파일 거절 / 전체 비우기
  · 추가 코드(#add=) 일괄 담기 · 확인 창 · 중복 건너뛰기 · 코드 붙여넣기 · 깨진 코드 방어
  · 묶음(그룹) 자동 인식(메모 앞부분) · 직접 묶음 지정 · 묶음 합계 · 기본 접힘 · 탭 펼침/접힘 · 펼친 뒤 수정·삭제
  · 시트 열림 동안 배경 스크롤 잠금·닫으면 위치 복원·바깥/Esc 닫기
  · 390/1280 가로 넘침 0 · 모든 input/textarea/select 16px 이상
  · 외부 전송 0 · 콘솔 오류 0 · 오프라인 실행
  · 스크린샷 downloads/fixed_cost/01~06
"""
import asyncio
import base64
import calendar
import json
import os
import re
import socket
import threading
from datetime import date, datetime, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from playwright.async_api import async_playwright

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(BASE))
SHOTS = os.path.join(ROOT, "downloads", "fixed_cost")
FIX = os.path.join(BASE, ".dev", "fixtures")
TODAY = date.today()

PASS, FAIL, ERRORS, EXTERNAL = [], [], [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  ✓ {name}")
    else:
        FAIL.append(f"{name} — {detail}")
        print(f"  ✗ {name} — {detail}")


# ── 날짜·계산 (app.js 와 같은 방식) ─────────────────────
def add_months(d, n):
    y = d.year + (d.month - 1 + n) // 12
    m = (d.month - 1 + n) % 12 + 1
    last = calendar.monthrange(y, m)[1]
    return date(y, m, min(d.day, last))


def pay_day(item, ref=TODAY):
    if item["day"] is None:
        return None
    last = calendar.monthrange(ref.year, ref.month)[1]
    return last if item["day"] == 0 else min(item["day"], last)


def pay_status(item, ref=TODAY):
    d = pay_day(item, ref)
    if d is None:
        return "none"
    if d < ref.day:
        return "past"
    if d == ref.day:
        return "today"
    return "left"


def badge_text(item, ref=TODAY):
    if not item["maturity"]:
        return None
    d = date.fromisoformat(item["maturity"])
    days = (d - ref).days
    if days < 0:
        return f"만기 {abs(days)}일 지남"
    if days == 0:
        return "오늘 만기"
    if days <= 60:
        return f"D-{days}"
    months = (d.year - ref.year) * 12 + (d.month - ref.month)
    if d.day < ref.day:
        months -= 1
    if months <= 0:
        return f"만기 {days}일 남음"
    return f"만기 {months}개월 남음"


def grouped(n):
    return f"{n:,}"


def won(n):
    return f"{n:,}원"


def pct(x):
    v = round(x * 10) / 10
    return (str(int(v)) if float(v).is_integer() else f"{v:.1f}") + "%"


def compact(n):
    if not n:
        return "0원"
    if n >= 100000000:
        v = round(n / 100000000, 1)
        return (str(int(v)) if float(v).is_integer() else f"{v:.1f}") + "억원"
    if n >= 10000:
        v = n / 10000
        v = round(v) if v >= 10 else round(v * 10) / 10
        return (str(int(v)) if float(v).is_integer() else str(v)) + "만원"
    return won(n)


# ── 시드 ─────────────────────────
PARTS = [
    {"id": "loan", "name": "이자·대출", "color": "#3182F6"},
    {"id": "insurance", "name": "보험", "color": "#0FA47A"},
    {"id": "comm", "name": "통신·구독", "color": "#6B4EFF"},
    {"id": "rent", "name": "렌탈·할부", "color": "#F26B1D"},
    {"id": "living", "name": "생활·관리", "color": "#00B2C9"},
    {"id": "etc", "name": "기타", "color": "#8B95A1"},
]


def build_seed():
    return [
        {"id": "seed-col", "name": "콜레오스 할부", "partId": "rent", "amount": 482000, "day": 25,
         "pay": "국민카드", "maturity": add_months(TODAY, 19).isoformat(), "memo": "48개월 중 29회차",
         "createdAt": 9, "updatedAt": 9},
        {"id": "seed-loan", "name": "주택담보대출 이자", "partId": "loan", "amount": 612000, "day": 5,
         "pay": "신한은행", "maturity": "", "memo": "", "createdAt": 8, "updatedAt": 8},
        {"id": "seed-ins", "name": "실손보험", "partId": "insurance", "amount": 78900, "day": 10,
         "pay": "삼성화재", "maturity": (TODAY + timedelta(days=40)).isoformat(), "memo": "4세대",
         "createdAt": 7, "updatedAt": 7},
        {"id": "seed-kt", "name": "KT 인터넷", "partId": "comm", "amount": 33000, "day": 15,
         "pay": "자동이체", "maturity": "", "memo": "", "createdAt": 6, "updatedAt": 6},
        {"id": "seed-netflix", "name": "넷플릭스", "partId": "comm", "amount": 17000, "day": TODAY.day,
         "pay": "카카오뱅크", "maturity": "", "memo": "스탠다드", "createdAt": 5, "updatedAt": 5},
        {"id": "seed-water", "name": "정수기 렌탈", "partId": "rent", "amount": 29900, "day": 0,
         "pay": "코웨이", "maturity": add_months(TODAY, 6).isoformat(), "memo": "",
         "createdAt": 4, "updatedAt": 4},
        {"id": "seed-gas", "name": "도시가스", "partId": "living", "amount": 38000, "day": 30,
         "pay": "자동이체", "maturity": "", "memo": "", "createdAt": 3, "updatedAt": 3},
        {"id": "seed-offering", "name": "교회 헌금", "partId": "etc", "amount": 100000, "day": 3,
         "pay": "현금", "maturity": "", "memo": "", "createdAt": 2, "updatedAt": 2},
        {"id": "seed-checkup", "name": "정기검진", "partId": "living", "amount": 20000, "day": None,
         "pay": "", "maturity": "", "memo": "2개월에 한 번", "createdAt": 1, "updatedAt": 1},
    ]


SEED = build_seed()

# ── 묶음(그룹) 시료 — 개인 정보 없는 테스트 값 ─────────
#  메모 앞부분 ‘테스트 가전구독’이 같은 7건 → 자동으로 한 묶음.
#  ‘테스트카드’처럼 카드 이름이 메모 앞부분인 항목은 2건이 같은 메모여도 묶지 않는다.
GROUP_NAME = "테스트 가전구독"
GROUP_AMOUNTS = [21000, 23000, 19000, 17000, 15000, 13000, 11000]
GROUP_TOTAL = sum(GROUP_AMOUNTS)


def build_group_seed():
    items = [dict(it) for it in SEED]
    for i, amount in enumerate(GROUP_AMOUNTS):
        items.append({"id": f"grp-{i + 1}", "name": f"테스트 구독 기기 {chr(65 + i)}", "partId": "rent",
                      "amount": amount, "day": 10, "pay": "", "maturity": add_months(TODAY, 18).isoformat(),
                      "memo": "테스트 가전구독 · 테스트카드", "createdAt": 9, "updatedAt": 9})
    items.append({"id": "grp-comm", "name": "테스트 통신 요금", "partId": "comm", "amount": 42120,
                  "day": 13, "pay": "", "maturity": "", "memo": "테스트카드 · 할인 후 합계",
                  "createdAt": 9, "updatedAt": 9})
    items.append({"id": "grp-phone", "name": "테스트 알뜰폰", "partId": "comm", "amount": 27500,
                  "day": 13, "pay": "", "maturity": "", "memo": "테스트카드 · 매월 24일 승인",
                  "createdAt": 9, "updatedAt": 9})
    items.append({"id": "grp-ins", "name": "테스트 실비", "partId": "insurance", "amount": 9900,
                  "day": 13, "pay": "", "maturity": "", "memo": "테스트카드 · 매월 24일 승인",
                  "createdAt": 9, "updatedAt": 9})
    items.append({"id": "grp-alone", "name": "테스트 단독 항목", "partId": "etc", "amount": 5500,
                  "day": None, "pay": "", "maturity": "", "memo": "테스트 스트리밍 · 테스트카드",
                  "createdAt": 9, "updatedAt": 9})
    items.append({"id": "grp-free", "name": "테스트 자유 항목", "partId": "living", "amount": 15000,
                  "day": 20, "pay": "", "maturity": "", "memo": "",
                  "createdAt": 9, "updatedAt": 9})
    return items


GROUP_SEED = build_group_seed()
GROUP_SINGLES = len(GROUP_SEED) - len(GROUP_AMOUNTS)
GROUP_SEED_TOTAL = sum(it["amount"] for it in GROUP_SEED)
PAY_LIKE_RE = re.compile(r"(카드|은행|뱅크|체크|페이|캐피탈|증권)$")


def is_pay_like(name):
    return bool(PAY_LIKE_RE.search(name)) or "카드" in name


def group_name_of(item):
    own = (item.get("group") or "").strip()[:20]
    if own:
        return own
    memo = item.get("memo") or ""
    cut = memo.find(" · ")
    if cut <= 0:
        return ""
    head = memo[:cut].strip()
    if not head or is_pay_like(head):
        return ""
    return head[:20]


def expected_rows(items, mode="day"):
    """app.js 의 buildRows + sortRows 를 그대로 옮긴 기대 순서"""
    seen, rows = {}, []
    for it in items:
        name = group_name_of(it)
        if not name:
            rows.append({"type": "item", "item": it})
            continue
        if name not in seen:
            seen[name] = {"name": name, "items": []}
            rows.append({"type": "group", "obj": seen[name]})
        seen[name]["items"].append(it)
    filled = []
    for row in rows:
        if row["type"] == "group":
            if len(row["obj"]["items"]) >= 2:
                filled.append({"type": "group", "name": row["obj"]["name"], "items": row["obj"]["items"]})
            else:
                filled.append({"type": "item", "item": row["obj"]["items"][0]})
        else:
            filled.append(row)

    def its(row):
        return row["items"] if row["type"] == "group" else [row["item"]]

    def day(row):
        ds = [pay_day(it) for it in its(row)]
        ds = [d for d in ds if d is not None]
        return min(ds) if ds else 999

    def amount(row):
        return sum(it["amount"] for it in its(row))

    def name(row):
        return row["name"] if row["type"] == "group" else row["item"]["name"]

    def maturity(row):
        ms = sorted(date.fromisoformat(it["maturity"]) for it in its(row) if it.get("maturity"))
        return ms[0] if ms else None

    if mode == "amount":
        filled.sort(key=lambda r: (-amount(r), name(r)))
    elif mode == "name":
        filled.sort(key=lambda r: name(r))
    elif mode == "maturity":
        filled.sort(key=lambda r: (0, maturity(r), -amount(r)) if maturity(r)
                    else (1, date(9999, 1, 1), -amount(r)))
    else:
        filled.sort(key=lambda r: (day(r), -amount(r), name(r)))
    return ["g:" + r["name"] if r["type"] == "group" else r["item"]["id"] for r in filled]


def row_keys(items, labels, mode):
    """DOM 순서 라벨을 (정렬 기준) 값으로 옮긴다"""
    by_id = {it["id"]: it for it in items}
    groups = {}
    for it in items:
        nm = group_name_of(it)
        if nm:
            groups.setdefault(nm, []).append(it)
    out = []
    for label in labels:
        if label.startswith("g:"):
            its = groups[label[2:]]
        else:
            its = [by_id[label]]
        if mode == "amount":
            out.append(-sum(it["amount"] for it in its))
        elif mode == "maturity":
            ms = sorted(date.fromisoformat(it["maturity"]) for it in its if it.get("maturity"))
            out.append((0, ms[0]) if ms else (1, date(9999, 1, 1)))
        else:
            ds = [pay_day(it) for it in its]
            ds = [d for d in ds if d is not None]
            out.append((min(ds) if ds else 999, -sum(it["amount"] for it in its)))
    return out


# ── 일괄 담기(추가 코드) 시료 — 개인 정보 없는 테스트 값 ─────────
BULK_ITEMS = [
    {"name": "테스트 렌탈 A", "amount": 12000, "day": 10, "partId": "rent",
     "maturity": "2031-10-16", "memo": "일괄 담기 확인"},
    {"name": "테스트 구독 B", "amount": 9900, "day": 10, "part": "통신·구독",
     "memo": "일괄 담기 확인"},
    {"name": "테스트 관리 C", "amount": 8000, "partId": "living"},
]
BULK_TOTAL = sum(it["amount"] for it in BULK_ITEMS)


def add_code(items):
    payload = json.dumps({"items": items}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


BULK_CODE = add_code(BULK_ITEMS)

PASTE_ITEMS = [
    {"name": "테스트 붙여넣기 E", "amount": 3000, "day": 15, "partId": "etc"},
    {"name": "테스트 붙여넣기 F", "amount": 2000, "day": 20, "partId": "living"},
]
PASTE_TOTAL = sum(it["amount"] for it in PASTE_ITEMS)
PASTE_CODE = add_code(PASTE_ITEMS)

STATUS_TEXT = {
    "past": "이번 달은 이미 나갔어요",
    "today": "오늘이 결제일이에요",
    "left": "이번 달에 아직 나가지 않았어요",
}



def totals(items):
    total = paid = left = 0
    for it in items:
        total += it["amount"]
        if pay_status(it) == "past":
            paid += it["amount"]
        else:
            left += it["amount"]
    return total, paid, left


def part_total(part_id):
    return sum(it["amount"] for it in SEED if it["partId"] == part_id)


ALL_TOTAL, ALL_PAID, ALL_LEFT = totals(SEED)
DAY_ORDER = [it["id"] for it in sorted(
    SEED,
    key=lambda it: (999 if pay_day(it) is None else pay_day(it), -it["amount"], it["name"]),
)]
AMOUNT_ORDER = [it["id"] for it in sorted(SEED, key=lambda it: (-it["amount"], it["name"]))]
MATURITY_ORDER = ["seed-ins", "seed-water", "seed-col", "seed-loan", "seed-offering",
                  "seed-gas", "seed-kt", "seed-checkup", "seed-netflix"]


# ── 서버 ─────────────────────────
class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def start_server():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    handler = lambda *a, **kw: QuietHandler(*a, directory=BASE, **kw)
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


# ── 페이지 ─────────────────────────
async def new_page(browser, width=390, height=844, seed=None):
    ctx = await browser.new_context(
        viewport={"width": width, "height": height},
        device_scale_factor=2,
        accept_downloads=True,
        locale="ko-KR",
        timezone_id="Asia/Seoul",
    )
    page = await ctx.new_page()
    page.on("console", lambda m: ERRORS.append(f"[{m.type}] {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: ERRORS.append(f"[pageerror] {e}"))
    page.on("request", lambda r: EXTERNAL.append(r.url)
            if r.url.startswith("http") and "127.0.0.1" not in r.url else None)
    if seed is not None:
        payload = json.dumps({"version": 1, "parts": PARTS, "items": seed,
                              "ui": {"tab": "all", "sort": "day", "collapsed": False}}, ensure_ascii=False)
        await page.add_init_script(
            "(function () { try { if (!localStorage.getItem('fixedcost.v1'))"
            " localStorage.setItem('fixedcost.v1', " + json.dumps(payload) + "); } catch (e) {} })();"
        )
    else:
        await page.add_init_script("try { localStorage.clear(); } catch (e) {}")
    return ctx, page


async def goto(page, port):
    await page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="networkidle")
    await page.wait_for_function("document.documentElement.dataset.ready === '1'")


async def order_of(page):
    return await page.eval_on_selector_all("#itemList .item", "els => els.map(e => e.dataset.id)")


async def _rows(page):
    """목록 카드 순서 — 개별은 id, 묶음은 'g:이름'"""
    return await page.evaluate(
        "() => Array.from(document.querySelectorAll('#itemList > li'))"
        ".map(el => el.dataset.group ? 'g:' + el.dataset.group : el.dataset.id)")


async def _items(page):
    return await page.evaluate("() => JSON.parse(localStorage.getItem('fixedcost.v1')).items")


async def to_top(page):
    await page.evaluate(
        "window.scrollTo(0, 0); const t = document.getElementById('partTabs'); if (t) t.scrollLeft = 0;")
    await page.wait_for_timeout(260)


async def overflow_report(page):
    return await page.evaluate("""() => {
      const W = window.innerWidth;
      const bad = [];
      const de = document.documentElement;
      if (de.scrollWidth > de.clientWidth + 1) bad.push('html ' + de.scrollWidth + '>' + de.clientWidth);
      if (document.body.scrollWidth > W + 1) bad.push('body ' + document.body.scrollWidth + '>' + W);
      document.querySelectorAll('.app, .topbar, .summary, .tabs, .listbar, .item, .item-group, .group-head, .group-sum, .group-body, .fab, .sheet, .sheet-body, .empty, .modal, .toast, .bulk-row, .bulk-sum, .modal-choices, .code-input, .sheet-actions').forEach((el) => {
        const r = el.getBoundingClientRect();
        if (!r.width) return;
        if (r.right > W + 1 || r.left < -1) bad.push((el.className || el.tagName) + ' ' + Math.round(r.left) + '..' + Math.round(r.right));
      });
      return bad;
    }""")


async def tiny_font_inputs(page):
    return await page.evaluate("""() => Array.from(document.querySelectorAll('input, textarea, select'))
      .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
      .map((el) => ({ id: el.id || el.name || el.tagName, size: parseFloat(getComputedStyle(el).fontSize) }))
      .filter((f) => !(f.size >= 16));""")


async def run():
    os.makedirs(SHOTS, exist_ok=True)
    os.makedirs(FIX, exist_ok=True)

    srv, port = start_server()
    print(f"· 검증 서버 http://127.0.0.1:{port} (오늘 {TODAY.isoformat()})")

    async with async_playwright() as p:
        browser = await p.chromium.launch()

        # ─────────────────────────────────────────────
        print("\n[1] 첫 화면 · 예시 없는 빈 상태 · PWA 자원")
        ctx0, page0 = await new_page(browser)
        await goto(page0, port)
        check("앱 제목", "고정비용 가계부" in (await page0.title()))
        check("브랜드 제목", (await page0.inner_text(".brand-title")) == "고정비용 가계부")
        check("빈 상태 보임", await page0.is_visible("#emptyState"))
        check("빈 상태 문구", "아직 적은 고정비가 없어요" in (await page0.inner_text("#emptyTitle")))
        check("빈 상태 안내", "매달 숨만 쉬어도" in (await page0.inner_text("#emptyDesc")))
        check("빈 상태 버튼 글자", "항목 추가" in (await page0.inner_text("#emptyAdd")))
        check("빈 상태 버튼은 하나(항목 추가)", await page0.locator("#emptyState .btn").count() == 1)
        check("빈 상태 항목 추가 버튼", await page0.is_visible("#emptyAdd"))
        check("빈 상태에선 떠 있는 버튼 숨김", await page0.is_hidden("#addBtn"))
        check("첫 화면 목록 0개", await page0.locator(".item").count() == 0)
        check("첫 화면 저장 안 함", await page0.evaluate(
            "() => localStorage.getItem('fixedcost.v1')") is None)
        check("요약 0원", (await page0.inner_text("#sumTotal")) == "0")
        check("요약 캡션", (await page0.inner_text("#sumCaption")) == "전체 · 0건")
        check("비중 없음 표시", (await page0.inner_text("#sumShare")) == "—",
              await page0.inner_text("#sumShare"))
        check("목록 개수 표시", (await page0.inner_text("#listCount")) == "전체 0건")
        check("파트 탭 7개(전체+6)", await page0.locator("#partTabs .ptab").count() == 7,
              str(await page0.locator("#partTabs .ptab").count()))
        check("파트별 비중 빈 안내", "아직 담긴 고정비가 없어요" in (await page0.inner_text("#ratioList")))
        check("추가 버튼 보임", await page0.is_visible("#emptyAdd"))
        check("요약 기본 펼침", await page0.is_visible("#summaryBody"))

        manifest = await page0.evaluate("fetch('./manifest.webmanifest').then(r => r.json())")
        check("manifest 이름", manifest.get("name") == "고정비용 가계부", str(manifest.get("name")))
        check("manifest 짧은 이름", manifest.get("short_name") == "고정비")
        check("manifest 아이콘 3종", len(manifest.get("icons", [])) == 3)
        check("manifest 테마", manifest.get("theme_color") == "#F2F4F6")
        sw = await page0.evaluate("fetch('./sw.js').then(r => r.text())")
        check("sw 캐시 fixed-cost-v3", "fixed-cost-v3" in sw, sw[:80])
        html = await page0.evaluate("fetch('./index.html').then(r => r.text())")
        check("index ?v=3", "styles.css?v=3" in html and "app.js?v=3" in html)
        check("아이폰 viewport", 'width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover' in html)
        check("홈 화면 메타", "apple-mobile-web-app-capable" in html and "apple-mobile-web-app-title" in html)
        css = await page0.evaluate("fetch('./styles.css').then(r => r.text())")
        check("가로 넘침 차단(css)", "overflow-x: hidden" in css and "overflow-x: clip" in css)
        check("세로 바운스 차단(css)", "overscroll-behavior-y: contain" in css)
        check("확대 방지(css)", "-webkit-text-size-adjust: 100%" in css)
        check("터치 조작(css)", "touch-action: manipulation" in css)
        check("시트 스크롤 고정(css)", "touch-action: pan-y" in css and "overscroll-behavior: contain" in css)
        check("본문 잠금 클래스(css)", "body.modal-open" in css)
        for asset in ["icon.svg", "icon-180.png", "icon-192.png", "icon-512.png", "manifest.webmanifest"]:
            ok = await page0.evaluate(f"fetch('./{asset}').then(r => r.ok)")
            check(f"{asset} 제공", ok)
        from PIL import Image
        for name, size in [("icon-180.png", 180), ("icon-192.png", 192), ("icon-512.png", 512)]:
            with Image.open(os.path.join(BASE, name)) as im:
                check(f"{name} {size}×{size}", im.size == (size, size), str(im.size))
                check(f"{name} 꽉 찬 사각형", im.mode == "RGB", im.mode)
                px = im.convert("RGB").getpixel((2, 2))
                check(f"{name} 모서리까지 채움", sum(px) < 700 and px[2] > 150, str(px))
        app_src = open(os.path.join(BASE, "app.js"), encoding="utf-8").read()
        check("실시간 공유 코드 없음", "firebase" not in app_src.lower() and "websocket" not in app_src.lower())
        check("저장 키 fixedcost.v1", "fixedcost.v1" in app_src)
        check("예시 채우기 코드 없음", "seedExample" not in app_src and "exampleBtn" not in app_src)
        check("앱 버전 v1", "const VERSION = 1;" in app_src)

        check("빈 상태 요약은 간단히", await page0.is_hidden("#summaryBody .split")
              and await page0.is_hidden("#summaryBody .ratio"))
        await page0.screenshot(path=os.path.join(SHOTS, "06_empty_390.png"))
        check("06_empty_390.png", os.path.getsize(os.path.join(SHOTS, "06_empty_390.png")) > 15000)

        await page0.click("#summaryToggle")
        await page0.wait_for_timeout(250)
        check("빈 상태 접힘", await page0.is_hidden("#summaryBody"))
        check("빈 상태 접힘 요약 0원", (await page0.inner_text("#sumBrief")) == "0원")
        await page0.click("#summaryToggle")
        await page0.wait_for_timeout(200)
        check("다시 펼침", await page0.is_visible("#summaryBody"))
        await page0.click("#emptyAdd")
        await page0.wait_for_selector("#addWrap:not([hidden])")
        await page0.wait_for_timeout(200)
        check("빈 상태 버튼으로 추가 열림", await page0.is_visible("#addWrap"))
        await page0.click("#addClose")
        await page0.wait_for_timeout(250)
        check("추가 닫으면 빈 상태 유지", await page0.is_visible("#emptyState"))
        await ctx0.close()

        # ─────────────────────────────────────────────
        print("\n[2] 요약 카드 · 총합 · 1년 환산 · 나간 돈/남은 돈 · 파트별 비중")
        ctxA, pageA = await new_page(browser, seed=SEED)
        await goto(pageA, port)
        await pageA.wait_for_timeout(300)
        check("월 총합", (await pageA.inner_text("#sumTotal")) == grouped(ALL_TOTAL),
              f"{await pageA.inner_text('#sumTotal')} vs {grouped(ALL_TOTAL)}")
        check("1년 환산", (await pageA.inner_text("#sumYear")) == won(ALL_TOTAL * 12),
              await pageA.inner_text("#sumYear"))
        check("전체 대비 100%", (await pageA.inner_text("#sumShare")) == "100%")
        check("캡션 전체 9건", (await pageA.inner_text("#sumCaption")) == "전체 · 9건",
              await pageA.inner_text("#sumCaption"))
        check("이미 나간 돈", (await pageA.inner_text("#sumPaid")) == won(ALL_PAID),
              f"{await pageA.inner_text('#sumPaid')} vs {won(ALL_PAID)}")
        check("남은 돈", (await pageA.inner_text("#sumLeft")) == won(ALL_LEFT),
              f"{await pageA.inner_text('#sumLeft')} vs {won(ALL_LEFT)}")
        check("나간 돈+남은 돈=총합", ALL_PAID + ALL_LEFT == ALL_TOTAL, f"{ALL_PAID}+{ALL_LEFT}")
        split_paid = float(await pageA.evaluate(
            "parseFloat(document.getElementById('splitPaid').style.width)"))
        check("나간 돈 막대 비율", abs(split_paid - (ALL_PAID / ALL_TOTAL * 100)) < 0.1,
              f"{split_paid:.2f}%")
        split_left = float(await pageA.evaluate(
            "parseFloat(document.getElementById('splitLeft').style.width)"))
        check("막대 합 100%", abs(split_paid + split_left - 100) < 0.05, f"{split_paid}+{split_left}")
        check("오늘 날짜 표기", f"오늘 {TODAY.month}월 {TODAY.day}일 기준" == (await pageA.inner_text("#splitNote")))

        ratio_rows = await pageA.eval_on_selector_all(
            "#ratioList .ratio-item",
            "els => els.map(e => e.innerText.replace(/\\n/g, ' '))")
        check("파트별 비중 6줄", len(ratio_rows) == 6, str(ratio_rows))
        check("비중 1위 이자·대출", "이자·대출" in ratio_rows[0] and won(part_total("loan")) in ratio_rows[0],
              ratio_rows[0] if ratio_rows else "")
        check("비중 1위 퍼센트", pct(part_total("loan") / ALL_TOTAL * 100) in ratio_rows[0],
              ratio_rows[0] if ratio_rows else "")
        check("비중 막대 6칸", await pageA.locator("#ratioBar i").count() == 6)
        bar_sum = await pageA.evaluate(
            "Array.from(document.querySelectorAll('#ratioBar i')).reduce((s, el) => s + parseFloat(el.style.width), 0)")
        check("막대 폭 합 100%", abs(bar_sum - 100) < 0.3, f"{bar_sum:.2f}")
        check("생활·관리 비중 줄", any("생활·관리" in r and won(58000) in r for r in ratio_rows), str(ratio_rows))

        print("\n[2b] 요약 카드 접기/펼치기 · 접힘 기억")
        expanded_h = await pageA.evaluate("document.getElementById('summaryCard').getBoundingClientRect().height")
        await pageA.click("#summaryToggle")
        await pageA.wait_for_timeout(300)
        collapsed_h = await pageA.evaluate("document.getElementById('summaryCard').getBoundingClientRect().height")
        check("헤더 누르면 접힘", await pageA.is_hidden("#summaryBody"))
        check("접힘이 더 짧음", collapsed_h < expanded_h - 100, f"{collapsed_h} vs {expanded_h}")
        check("접힘 요약 금액", (await pageA.inner_text("#sumBrief")) == won(ALL_TOTAL),
              await pageA.inner_text("#sumBrief"))
        check("접힘 aria-expanded=false", (await pageA.get_attribute("#summaryToggle", "aria-expanded")) == "false")
        check("접힘 캡션 숨김", await pageA.is_hidden("#sumCaption"))
        await pageA.reload(wait_until="networkidle")
        await pageA.wait_for_function("document.documentElement.dataset.ready === '1'")
        await pageA.wait_for_timeout(200)
        check("접힘 상태 새로고침 후 유지", await pageA.is_hidden("#summaryBody"))
        check("접힘 상태 저장", await pageA.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).ui.collapsed") is True)
        await pageA.click("#summaryToggle")
        await pageA.wait_for_timeout(250)
        check("펼치면 본문 다시 보임", await pageA.is_visible("#summaryBody"))
        check("펼침 aria-expanded=true", (await pageA.get_attribute("#summaryToggle", "aria-expanded")) == "true")

        # ─────────────────────────────────────────────
        print("\n[3] 파트 탭 · 탭별 합계와 비중")
        tab_names = await pageA.eval_on_selector_all("#partTabs .ptab-name", "els => els.map(e => e.innerText)")
        check("탭 이름 순서", tab_names == ["전체", "이자·대출", "보험", "통신·구독", "렌탈·할부", "생활·관리", "기타"],
              str(tab_names))
        check("전체 탭 선택됨", (await pageA.get_attribute('#partTabs [data-part="all"]', "aria-selected")) == "true")
        check("탭별 금액(이자·대출)", compact(part_total("loan")) in (await pageA.inner_text('#partTabs [data-part="loan"]')))
        check("탭별 금액(통신·구독)", compact(part_total("comm")) in (await pageA.inner_text('#partTabs [data-part="comm"]')))

        await pageA.click('#partTabs [data-part="comm"]')
        await pageA.wait_for_timeout(250)
        comm_total = part_total("comm")
        check("통신·구독 탭 선택", (await pageA.get_attribute('#partTabs [data-part="comm"]', "aria-selected")) == "true")
        check("전체 탭 해제", (await pageA.get_attribute('#partTabs [data-part="all"]', "aria-selected")) == "false")
        check("탭 목록 2건", (await pageA.inner_text("#listCount")) == "통신·구독 2건",
              await pageA.inner_text("#listCount"))
        check("탭 필터 2개", await pageA.locator(".item").count() == 2)
        check("탭 합계", (await pageA.inner_text("#sumTotal")) == grouped(comm_total),
              f"{await pageA.inner_text('#sumTotal')} vs {grouped(comm_total)}")
        check("탭 요약 제목", (await pageA.inner_text("#sumLabel")) == "통신·구독")
        check("탭 전체 대비 비중", (await pageA.inner_text("#sumShare")) == pct(comm_total / ALL_TOTAL * 100),
              await pageA.inner_text("#sumShare"))
        check("탭 캡션", (await pageA.inner_text("#sumCaption")) == f"2건 · 전체의 {pct(comm_total / ALL_TOTAL * 100)}",
              await pageA.inner_text("#sumCaption"))
        check("탭 1년 환산", (await pageA.inner_text("#sumYear")) == won(comm_total * 12))
        check("탭 비중 줄 강조", await pageA.locator('#ratioList .ratio-item.on').count() == 1)

        detail_ids = await order_of(pageA)
        check("탭 필터 항목", sorted(detail_ids) == ["seed-kt", "seed-netflix"], str(detail_ids))

        await pageA.reload(wait_until="networkidle")
        await pageA.wait_for_function("document.documentElement.dataset.ready === '1'")
        check("탭 선택 새로고침 후 유지", (await pageA.get_attribute('#partTabs [data-part="comm"]', "aria-selected")) == "true")
        check("탭 필터 새로고침 후 2개", await pageA.locator(".item").count() == 2)

        await to_top(pageA)
        await pageA.screenshot(path=os.path.join(SHOTS, "04_tab_comm_390.png"))

        await pageA.click('#partTabs [data-part="rent"]')
        await pageA.wait_for_timeout(250)
        check("렌탈·할부 탭 합계", (await pageA.inner_text("#sumTotal")) == grouped(part_total("rent")))
        check("렌탈·할부 2건", await pageA.locator(".item").count() == 2)
        await to_top(pageA)
        await pageA.screenshot(path=os.path.join(SHOTS, "04_tab_rent_390.png"))

        await pageA.click('#partTabs [data-part="living"]')
        await pageA.wait_for_timeout(200)
        check("생활·관리 2건", await pageA.locator(".item").count() == 2)

        await pageA.click('#partTabs [data-part="all"]')
        await pageA.wait_for_timeout(250)
        check("전체로 돌아오면 9건", await pageA.locator(".item").count() == 9)
        check("전체 요약 복귀", (await pageA.inner_text("#sumLabel")) == "이번 달 고정비")

        # ─────────────────────────────────────────────
        print("\n[4] 자동이체일 정렬 · 이번 달 나간 돈/남은 돈")
        check("기본 정렬 결제일 순", (await pageA.input_value("#sortSelect")) == "day")
        check("결제일 순서", await order_of(pageA) == DAY_ORDER,
              f"{await order_of(pageA)} vs {DAY_ORDER}")

        badges = await pageA.eval_on_selector_all(
            "#itemList .item .day-badge", "els => els.map(e => e.innerText.replace(/\\n/g, ''))")
        check("첫 카드 3일", badges[0] == "3일", badges[0])
        check("말일 배지", badges[7] == "말일", str(badges))
        check("날짜 미정 배지", badges[-1] == "–미정", badges[-1])

        status = {}
        for seed_id in DAY_ORDER:
            status[seed_id] = await pageA.inner_text(f'[data-id="{seed_id}"] .badge.status-past, '
                                                    f'[data-id="{seed_id}"] .badge.status-today, '
                                                    f'[data-id="{seed_id}"] .badge.status-left, '
                                                    f'[data-id="{seed_id}"] .badge.status-none')
        check("지난 결제일은 지나감", all(status[it["id"]] == "지나감" for it in SEED
                                      if pay_status(it) == "past"), str(status))
        check("오늘(28일)은 오늘", status["seed-netflix"] == "오늘", status["seed-netflix"])
        check("30일은 남음", status["seed-gas"] == "남음", status["seed-gas"])
        check("말일은 남음", status["seed-water"] == "남음", status["seed-water"])
        check("날짜 미정 표시", status["seed-checkup"] == "날짜 미정", status["seed-checkup"])

        netflix = [it for it in SEED if it["id"] == "seed-netflix"][0]
        water = [it for it in SEED if it["id"] == "seed-water"][0]
        check("오늘 결제는 남은 돈에 포함", ALL_LEFT == sum(it["amount"] for it in SEED
                                                     if pay_status(it) in ("left", "today", "none")),
              str(ALL_LEFT))
        check("오늘 날짜 항목 존재", netflix["day"] == TODAY.day)
        check("말일 계산", pay_day(water) == calendar.monthrange(TODAY.year, TODAY.month)[1])

        await pageA.select_option("#sortSelect", "amount")
        await pageA.wait_for_timeout(250)
        check("금액 높은 순 정렬", await order_of(pageA) == AMOUNT_ORDER,
              f"{await order_of(pageA)} vs {AMOUNT_ORDER}")
        check("금액 정렬 저장", await pageA.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).ui.sort") == "amount")

        await pageA.select_option("#sortSelect", "maturity")
        await pageA.wait_for_timeout(250)
        check("만기 임박 순 정렬", await order_of(pageA) == MATURITY_ORDER,
              f"{await order_of(pageA)} vs {MATURITY_ORDER}")

        await pageA.select_option("#sortSelect", "name")
        await pageA.wait_for_timeout(250)
        names = await pageA.eval_on_selector_all("#itemList .item-name", "els => els.map(e => e.innerText)")
        check("이름 순 정렬", names == ["교회 헌금", "넷플릭스", "도시가스", "실손보험", "정기검진",
                                        "정수기 렌탈", "주택담보대출 이자", "콜레오스 할부", "KT 인터넷"], str(names))

        await pageA.select_option("#sortSelect", "day")
        await pageA.wait_for_timeout(250)
        check("결제일 순 복귀", await order_of(pageA) == DAY_ORDER)

        # ─────────────────────────────────────────────
        print("\n[5] 만기 D-day · 남은 개월 수")
        check("콜레오스 만기 개월", (await pageA.inner_text('[data-id="seed-col"] .badge.maturity'))
              == badge_text([it for it in SEED if it["id"] == "seed-col"][0]),
              await pageA.inner_text('[data-id="seed-col"] .badge.maturity'))
        check("실손보험 D-day", (await pageA.inner_text('[data-id="seed-ins"] .badge.maturity')) == "D-40",
              await pageA.inner_text('[data-id="seed-ins"] .badge.maturity'))
        check("정수기 만기 개월", (await pageA.inner_text('[data-id="seed-water"] .badge.maturity'))
              == "만기 6개월 남음", await pageA.inner_text('[data-id="seed-water"] .badge.maturity'))
        check("만기 없는 항목엔 배지 없음",
              await pageA.locator('[data-id="seed-kt"] .badge.maturity').count() == 0)
        check("D-day 배지 색 강조", await pageA.locator('[data-id="seed-ins"] .badge.maturity.soon').count() == 1)

        # ─────────────────────────────────────────────
        print("\n[6] 상세 보기")
        await pageA.click('[data-open="seed-col"]')
        await pageA.wait_for_selector("#detailWrap:not([hidden])")
        await pageA.wait_for_timeout(200)
        check("상세 제목", (await pageA.inner_text("#detailName")) == "콜레오스 할부")
        check("상세 금액", "482,000" in (await pageA.inner_text(".detail-amount")))
        check("상세 파트", "렌탈·할부" in (await pageA.inner_text(".detail-part")))
        detail_text = await pageA.inner_text("#detailBody")
        check("상세 자동이체일", "매월 25일 결제" in detail_text, detail_text)
        check("상세 나간 상태", STATUS_TEXT[pay_status([it for it in SEED if it["id"] == "seed-col"][0])]
              in detail_text, detail_text)
        check("상세 결제수단", "국민카드" in detail_text)
        check("상세 만기일", add_months(TODAY, 19).isoformat()[:4] in detail_text and "만기" in detail_text)
        check("상세 메모", "48개월 중 29회차" in detail_text)
        check("상세 1년 환산", won(482000 * 12) in detail_text)
        await pageA.screenshot(path=os.path.join(SHOTS, "03_detail_390.png"))
        check("03_detail_390.png", os.path.getsize(os.path.join(SHOTS, "03_detail_390.png")) > 20000)
        check("상세 열면 스크롤 잠금", await pageA.evaluate(
            "() => document.body.classList.contains('modal-open')"))
        await pageA.click("#detailClose")
        await pageA.wait_for_timeout(250)
        check("상세 닫기", await pageA.is_hidden("#detailWrap"))
        check("상세 닫으면 잠금 해제", await pageA.evaluate(
            "() => !document.body.classList.contains('modal-open')"))

        await pageA.click('[data-open="seed-netflix"]')
        await pageA.wait_for_selector("#detailWrap:not([hidden])")
        check("오늘 결제 상세 안내", "오늘이 결제일이에요" in (await pageA.inner_text("#detailBody")))
        await pageA.click("#detailClose")
        await pageA.wait_for_timeout(200)

        await pageA.click('[data-open="seed-checkup"]')
        await pageA.wait_for_selector("#detailWrap:not([hidden])")
        check("날짜 미정 상세 안내", "날짜 미정" in (await pageA.inner_text("#detailBody")))
        await pageA.click("#detailClose")
        await pageA.wait_for_timeout(200)

        # ─────────────────────────────────────────────
        print("\n[7] 스크린샷 · 390 홈")
        await to_top(pageA)
        await pageA.screenshot(path=os.path.join(SHOTS, "01_home_390.png"))
        check("01_home_390.png", os.path.getsize(os.path.join(SHOTS, "01_home_390.png")) > 40000)
        await pageA.click("#summaryToggle")
        await pageA.wait_for_timeout(300)
        await to_top(pageA)
        await pageA.screenshot(path=os.path.join(SHOTS, "05_summary_collapsed_390.png"))
        check("05_summary_collapsed_390.png",
              os.path.getsize(os.path.join(SHOTS, "05_summary_collapsed_390.png")) > 30000)
        await pageA.click("#summaryToggle")
        await pageA.wait_for_timeout(200)
        await ctxA.close()

        # ─────────────────────────────────────────────
        print("\n[8] 항목 추가 · 입력 검증 · 카드에서 수정/삭제")
        ctxB, pageB = await new_page(browser, seed=SEED)
        await goto(pageB, port)
        await pageB.wait_for_timeout(250)

        await pageB.click("#addBtn")
        await pageB.wait_for_selector("#addWrap:not([hidden])")
        await pageB.wait_for_timeout(250)
        check("추가 시트 제목", (await pageB.inner_text("#addTitle")) == "항목 추가")
        check("항목명 비어 있음", (await pageB.input_value("#fName")) == "")
        check("파트 칩 6개", await pageB.locator("#partChips [data-partchip]").count() == 6)
        check("빠른 항목 칩", await pageB.locator("#quickNames [data-quick]").count() >= 6)
        check("말일·날짜모름 기본 해제",
              (await pageB.get_attribute("#dayLast", "aria-pressed")) == "false"
              and (await pageB.get_attribute("#dayClear", "aria-pressed")) == "false")
        check("만기 빠른 선택 칩", await pageB.locator("#maturityChips [data-months]").count() == 5)
        check("추가 시트 열면 배경 잠금", await pageB.evaluate(
            "() => document.body.classList.contains('modal-open')"))

        await pageB.click('[data-quick="콜레오스 할부"]')
        check("빠른 항목으로 이름 채움", (await pageB.input_value("#fName")) == "콜레오스 할부")

        await pageB.fill("#fAmount", "482000")
        check("금액 콤마", (await pageB.input_value("#fAmount")) == "482,000",
              await pageB.input_value("#fAmount"))

        await pageB.fill("#fDay", "45")
        check("자동이체일 31 넘으면 31로", (await pageB.input_value("#fDay")) == "31",
              await pageB.input_value("#fDay"))

        await pageB.click("#dayLast")
        check("말일 선택", (await pageB.get_attribute("#dayLast", "aria-pressed")) == "true")
        check("말일 선택 시 숫자 비움", (await pageB.input_value("#fDay")) == "")
        await pageB.click("#dayClear")
        check("날짜 모름 선택", (await pageB.get_attribute("#dayClear", "aria-pressed")) == "true")

        await pageB.fill("#fName", "")
        await pageB.fill("#fDay", "0")
        await pageB.click("#addSave")
        await pageB.wait_for_timeout(250)
        check("이름 없이 저장 막힘", await pageB.is_visible("#addWrap"))
        check("이름 안내 토스트", "항목명" in (await pageB.inner_text("#toast")), await pageB.inner_text("#toast"))

        await pageB.fill("#fName", "자동차 보험")
        await pageB.fill("#fAmount", "")
        await pageB.click("#addSave")
        await pageB.wait_for_timeout(200)
        check("금액 없이 저장 막힘", "금액" in (await pageB.inner_text("#toast")), await pageB.inner_text("#toast"))

        await pageB.fill("#fAmount", "96000")
        await pageB.fill("#fDay", "0")
        await pageB.click("#addSave")
        await pageB.wait_for_timeout(200)
        check("0일은 막힘", "1~31" in (await pageB.inner_text("#toast")), await pageB.inner_text("#toast"))

        # 새 파트를 폼 안에서 만들기
        await pageB.click("#partAddBtn")
        check("새 파트 입력 열림", await pageB.is_visible("#partInline"))
        await pageB.fill("#fNewPart", "자동차")
        await pageB.click("#fNewPartAdd")
        await pageB.wait_for_timeout(250)
        check("폼에 새 파트 칩", await pageB.locator("#partChips [data-partchip]").count() == 7)
        check("새 파트 자동 선택", (await pageB.get_attribute('[data-partchip="' + await pageB.get_attribute(
            '#partChips [data-partchip]:last-child', 'data-partchip') + '"]', "aria-selected")) == "true")
        new_part_id = await pageB.get_attribute("#partChips [data-partchip]:last-child", "data-partchip")
        check("새 파트 저장", await pageB.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).parts.some(p => p.name === '자동차')"))
        check("새 파트 탭 생김", await pageB.locator("#partTabs .ptab").count() == 8)

        await pageB.fill("#fDay", "20")
        await pageB.fill("#fPay", "DB손해보험")
        await pageB.fill("#fMaturity", add_months(TODAY, 12).isoformat())
        await pageB.wait_for_timeout(150)
        check("만기 계산 안내", "만기" in (await pageB.inner_text("#maturityCalc")),
              await pageB.inner_text("#maturityCalc"))
        check("만기 안내 1년", "만기 12개월 남음" in (await pageB.inner_text("#maturityCalc")),
              await pageB.inner_text("#maturityCalc"))

        await pageB.wait_for_timeout(2500)
        await pageB.evaluate("document.getElementById('addBody').scrollTop = 0")
        await pageB.screenshot(path=os.path.join(SHOTS, "02_add_390.png"))
        check("02_add_390.png", os.path.getsize(os.path.join(SHOTS, "02_add_390.png")) > 25000)

        await pageB.click("#addSave")
        await pageB.wait_for_timeout(350)
        check("저장 후 시트 닫힘", await pageB.is_hidden("#addWrap"))
        check("저장 토스트", "저장" in (await pageB.inner_text("#toast")), await pageB.inner_text("#toast"))
        check("항목 10건", await pageB.locator(".item").count() == 10, str(await pageB.locator(".item").count()))
        new_total = ALL_TOTAL + 96000
        check("총합 갱신", (await pageB.inner_text("#sumTotal")) == grouped(new_total),
              await pageB.inner_text("#sumTotal"))
        check("저장 내용 확인", await pageB.evaluate(
            "() => { const d = JSON.parse(localStorage.getItem('fixedcost.v1'));"
            " const it = d.items.find(i => i.name === '자동차 보험');"
            " return it && it.amount === 96000 && it.day === 20 && it.partId === '"
            + new_part_id + "'; }"))
        car_card = await pageB.inner_text('[data-id]')
        check("카드에 새 항목", await pageB.locator(".item", has_text="자동차 보험").count() == 1)
        check("카드에 만기 배지", "만기 12개월 남음" in (await pageB.inner_text(
            '.item:has-text("자동차 보험")')), await pageB.inner_text('.item:has-text("자동차 보험")'))

        # 수정
        car_id = await pageB.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).items.find(i => i.name === '자동차 보험').id")
        await pageB.click(f'[data-edit="{car_id}"]')
        await pageB.wait_for_selector("#addWrap:not([hidden])")
        await pageB.wait_for_timeout(250)
        check("수정 제목", (await pageB.inner_text("#addTitle")) == "항목 수정")
        check("수정 이름 채움", (await pageB.input_value("#fName")) == "자동차 보험")
        check("수정 금액 채움", (await pageB.input_value("#fAmount")) == "96,000")
        check("수정 이체일 채움", (await pageB.input_value("#fDay")) == "20")
        check("수정 파트 선택", (await pageB.get_attribute(f'[data-partchip="{new_part_id}"]', "aria-selected")) == "true")
        await pageB.fill("#fAmount", "108000")
        await pageB.fill("#fPay", "현대해상")
        await pageB.click("#addSave")
        await pageB.wait_for_timeout(350)
        check("수정 저장", "수정" in (await pageB.inner_text("#toast")), await pageB.inner_text("#toast"))
        check("카드 금액 갱신", "108,000원" in (await pageB.inner_text('.item:has-text("자동차 보험")')))
        check("수정 후 총합", (await pageB.inner_text("#sumTotal")) == grouped(ALL_TOTAL + 108000))
        check("수정 내용 저장", await pageB.evaluate(
            "() => { const d = JSON.parse(localStorage.getItem('fixedcost.v1'));"
            " const it = d.items.find(i => i.name === '자동차 보험');"
            " return it.amount === 108000 && it.pay === '현대해상'; }"))

        # 상세에서 수정
        await pageB.click(f'[data-open="{car_id}"]')
        await pageB.wait_for_selector("#detailWrap:not([hidden])")
        check("상세 수정 버튼", await pageB.is_visible("#detailEdit"))
        await pageB.click("#detailEdit")
        await pageB.wait_for_timeout(250)
        check("상세→수정 이어짐", (await pageB.inner_text("#addTitle")) == "항목 수정"
              and (await pageB.input_value("#fName")) == "자동차 보험")
        await pageB.click("#addClose")
        await pageB.wait_for_timeout(200)
        check("수정 취소하면 그대로 10건", await pageB.locator(".item").count() == 10)

        # 카드에서 바로 삭제
        await pageB.click(f'[data-del="{car_id}"]')
        await pageB.wait_for_timeout(250)
        check("카드 삭제 확인 창", await pageB.is_visible("#confirmWrap"))
        check("확인 창에 이름", "자동차 보험" in (await pageB.inner_text("#confirmTitle"))
              or "자동차 보험" in (await pageB.inner_text("#confirmDesc")))
        await pageB.click("#confirmCancel")
        await pageB.wait_for_timeout(200)
        check("취소하면 남아 있음", await pageB.locator(".item").count() == 10)
        await pageB.click(f'[data-del="{car_id}"]')
        await pageB.wait_for_timeout(200)
        await pageB.click("#confirmOk")
        await pageB.wait_for_timeout(300)
        check("삭제됨", await pageB.locator(".item").count() == 9)
        check("삭제 후 총합", (await pageB.inner_text("#sumTotal")) == grouped(ALL_TOTAL))
        check("삭제 토스트", "지웠" in (await pageB.inner_text("#toast")), await pageB.inner_text("#toast"))
        check("삭제 저장", await pageB.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).items.length") == 9)

        # 비어 있는 새 탭은 안내 문구
        await pageB.click(f'#partTabs [data-part="{new_part_id}"]')
        await pageB.wait_for_timeout(250)
        check("빈 파트 안내", await pageB.is_visible("#emptyState"))
        check("빈 파트 문구", "이 파트에는 아직 고정비가 없어요" in (await pageB.inner_text("#emptyTitle")),
              await pageB.inner_text("#emptyTitle"))
        await pageB.click('#partTabs [data-part="all"]')
        await pageB.wait_for_timeout(200)

        # ─────────────────────────────────────────────
        print("\n[9] 파트 관리 · 이름 변경 · 삭제")
        await pageB.click("#moreBtn")
        await pageB.wait_for_selector("#moreWrap:not([hidden])")
        check("더보기 안내", "9건" in (await pageB.inner_text("#moreInfo")))
        await pageB.click("#partManageBtn")
        await pageB.wait_for_selector("#partWrap:not([hidden])")
        await pageB.wait_for_timeout(250)
        check("파트 관리 7줄", await pageB.locator("#partRows .part-row").count() == 7,
              str(await pageB.locator("#partRows .part-row").count()))
        check("항목 있는 파트 삭제 막힘", await pageB.is_disabled('#partRows [data-part-del="loan"]'))
        check("빈 파트 삭제 가능", not await pageB.is_disabled(f'#partRows [data-part-del="{new_part_id}"]'))

        await pageB.fill(f'[data-part-input="{new_part_id}"]', "차량")
        await pageB.press(f'[data-part-input="{new_part_id}"]', "Enter")
        await pageB.wait_for_timeout(300)
        check("파트 이름 변경", await pageB.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).parts.some(p => p.name === '차량')"))
        check("탭 이름도 변경", "차량" in (await pageB.inner_text("#partTabs")),
              await pageB.inner_text("#partTabs"))

        await pageB.fill(f'[data-part-input="{new_part_id}"]', "보험")
        await pageB.press(f'[data-part-input="{new_part_id}"]', "Enter")
        await pageB.wait_for_timeout(300)
        check("중복 이름 거절", "같은 이름" in (await pageB.inner_text("#toast")), await pageB.inner_text("#toast"))
        check("중복 이름 되돌림", await pageB.input_value(f'[data-part-input="{new_part_id}"]') == "차량",
              await pageB.input_value(f'[data-part-input="{new_part_id}"]'))

        await pageB.click(f'#partRows [data-part-del="{new_part_id}"]')
        await pageB.wait_for_timeout(250)
        check("파트 삭제 확인 창", await pageB.is_visible("#confirmWrap"))
        await pageB.click("#confirmOk")
        await pageB.wait_for_timeout(300)
        check("파트 삭제됨", await pageB.locator("#partRows .part-row").count() == 6)
        check("탭 7개로 복귀", await pageB.locator("#partTabs .ptab").count() == 7)
        await pageB.click("#partClose")
        await pageB.wait_for_timeout(250)
        check("파트 관리 닫으면 원래 화면", await pageB.is_hidden("#partWrap"))
        check("파트 관리 닫으면 잠금 해제", await pageB.evaluate(
            "() => !document.body.classList.contains('modal-open')"))

        # ─────────────────────────────────────────────
        print("\n[10] JSON 백업 · 복원 · 전체 비우기")
        ctxC, pageC = await new_page(browser, seed=SEED)
        await goto(pageC, port)
        await pageC.wait_for_timeout(250)
        await pageC.click("#moreBtn")
        await pageC.wait_for_selector("#moreWrap:not([hidden])")
        backup_path = os.path.join(FIX, "fixed_cost_backup.json")
        async with pageC.expect_download() as dl_info:
            await pageC.click("#backupBtn")
        download = await dl_info.value
        await download.save_as(backup_path)
        check("백업 파일 내려받음", os.path.getsize(backup_path) > 200)
        with open(backup_path, encoding="utf-8") as fh:
            backup = json.load(fh)
        check("백업 형식", backup.get("app") == "fixed-cost" and backup.get("version") == 1)
        check("백업 항목 9건", len(backup.get("items", [])) == 9, str(len(backup.get("items", []))))
        check("백업 파트 6개", len(backup.get("parts", [])) == 6)
        check("백업 파일명", download.suggested_filename.startswith("고정비용_가계부_"),
              download.suggested_filename)

        await pageC.click("#moreClose")
        await pageC.wait_for_timeout(200)
        await pageC.click('[data-del="seed-kt"]')
        await pageC.wait_for_timeout(200)
        await pageC.click("#confirmOk")
        await pageC.wait_for_timeout(300)
        check("복원 전 8건", await pageC.locator(".item").count() == 8)

        await pageC.click("#moreBtn")
        await pageC.wait_for_selector("#moreWrap:not([hidden])")
        await pageC.set_input_files("#restoreInput", backup_path)
        await pageC.wait_for_timeout(400)
        check("복원 방식 선택 창", await pageC.is_visible("#restoreWrap"))
        restore_desc = await pageC.inner_text("#restoreDesc")
        check("복원 선택 안내 문구", "8건" in restore_desc and "9건" in restore_desc, restore_desc)
        check("복원 선택 버튼 3개", await pageC.locator("#restoreWrap .btn").count() == 3)
        bad_restore = await overflow_report(pageC)
        check("복원 선택 창 가로 넘침 0", not bad_restore, str(bad_restore))
        await pageC.click("#restoreCancel")
        await pageC.wait_for_timeout(250)
        check("복원 취소하면 그대로 8건", await pageC.locator(".item").count() == 8)
        check("복원 취소하면 창 닫힘", await pageC.is_hidden("#restoreWrap"))
        check("복원 취소 후 저장 그대로", await pageC.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).items.length") == 8)

        # 합치기 — 기존에 새로 적은 항목은 그대로 두고 백업 항목만 더 해야 한다
        await pageC.click("#addBtn")
        await pageC.wait_for_selector("#addWrap:not([hidden])")
        await pageC.wait_for_timeout(200)
        await pageC.fill("#fName", "합치기 확인 항목")
        await pageC.fill("#fAmount", "5000")
        await pageC.click("#addSave")
        await pageC.wait_for_timeout(350)
        check("합치기 전 9건", await pageC.locator(".item").count() == 9,
              str(await pageC.locator(".item").count()))

        await pageC.click("#moreBtn")
        await pageC.wait_for_selector("#moreWrap:not([hidden])")
        await pageC.set_input_files("#restoreInput", backup_path)
        await pageC.wait_for_timeout(400)
        await pageC.click("#restoreMerge")
        await pageC.wait_for_timeout(450)
        check("합치면 10건", await pageC.locator(".item").count() == 10,
              str(await pageC.locator(".item").count()))
        check("합치기 토스트", "합쳤" in (await pageC.inner_text("#toast")), await pageC.inner_text("#toast"))
        check("합치면 KT 돌아옴", await pageC.locator(".item", has_text="KT 인터넷").count() == 1)
        check("합치면 새 항목 유지", await pageC.locator(".item", has_text="합치기 확인 항목").count() == 1)
        check("합치면 총합", (await pageC.inner_text("#sumTotal")) == grouped(ALL_TOTAL + 5000),
              await pageC.inner_text("#sumTotal"))

        # 덮어쓰기 — 백업 내용 그대로
        await pageC.click("#moreBtn")
        await pageC.wait_for_selector("#moreWrap:not([hidden])")
        await pageC.set_input_files("#restoreInput", backup_path)
        await pageC.wait_for_timeout(400)
        await pageC.click("#restoreOverwrite")
        await pageC.wait_for_timeout(450)
        check("덮어쓰면 9건", await pageC.locator(".item").count() == 9,
              str(await pageC.locator(".item").count()))
        check("덮어쓰기 토스트", "덮어썼" in (await pageC.inner_text("#toast")), await pageC.inner_text("#toast"))
        check("덮어쓰면 새 항목 사라짐", await pageC.locator(".item", has_text="합치기 확인 항목").count() == 0)
        check("복원 후 총합", (await pageC.inner_text("#sumTotal")) == grouped(ALL_TOTAL))

        bad_path = os.path.join(FIX, "not_backup.json")
        with open(bad_path, "w", encoding="utf-8") as fh:
            fh.write("이건 백업 파일이 아니에요")
        await pageC.click("#moreBtn")
        await pageC.wait_for_selector("#moreWrap:not([hidden])")
        await pageC.set_input_files("#restoreInput", bad_path)
        await pageC.wait_for_timeout(400)
        check("잘못된 파일 거절", await pageC.is_hidden("#restoreWrap"))
        check("잘못된 파일 토스트", "읽지 못했" in (await pageC.inner_text("#toast")), await pageC.inner_text("#toast"))
        check("잘못된 파일 후 그대로", await pageC.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).items.length") == 9)

        await pageC.click("#clearAllBtn")
        await pageC.wait_for_timeout(250)
        check("전체 비우기 확인 창", await pageC.is_visible("#confirmWrap"))
        await pageC.click("#confirmOk")
        await pageC.wait_for_timeout(350)
        check("전체 비우기 0건", await pageC.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).items.length") == 0)
        check("전체 비우면 빈 상태", await pageC.is_visible("#emptyState"))
        check("비우고 나면 더보기 닫힘", await pageC.is_hidden("#moreWrap"))
        await ctxC.close()

        # ─────────────────────────────────────────────
        print("\n[11] 추가창 고정 · 배경 스크롤 잠금 · 닫으면 위치 복원")
        ctxD, pageD = await new_page(browser, seed=SEED)
        await goto(pageD, port)
        await pageD.wait_for_timeout(300)
        page_h = await pageD.evaluate("document.documentElement.scrollHeight")
        check("스크롤 가능한 페이지", page_h > 900, str(page_h))
        await pageD.evaluate("window.scrollTo(0, 420)")
        await pageD.wait_for_timeout(200)
        before_y = await pageD.evaluate("window.scrollY")
        check("스크롤 이동", before_y > 300, str(before_y))

        await pageD.click("#addBtn")
        await pageD.wait_for_timeout(350)
        check("시트 열림", await pageD.is_visible("#addWrap"))
        check("body.modal-open", await pageD.evaluate(
            "() => document.body.classList.contains('modal-open')"))
        check("body 고정(fixed)", (await pageD.evaluate(
            "() => getComputedStyle(document.body).position")) == "fixed")
        top_value = await pageD.evaluate("document.body.style.top")
        check("body top = -스크롤 위치", top_value == f"-{int(before_y)}px", top_value)
        sheet_css = await pageD.evaluate("""() => {
          const s = getComputedStyle(document.querySelector('#addWrap .sheet'));
          const b = getComputedStyle(document.getElementById('addBody'));
          return { ox: s.overflowX, tz: s.touchAction, ob: s.overscrollBehavior,
                   box: b.overflowX, btz: b.touchAction, bob: b.overscrollBehavior };
        }""")
        check("시트 가로 넘침 숨김", sheet_css["ox"] == "hidden", str(sheet_css))
        check("시트 세로만 스크롤", "pan-y" in sheet_css["tz"], str(sheet_css))
        check("시트 바운스 차단", sheet_css["ob"] == "contain", str(sheet_css))
        check("시트본문 가로 넘침 숨김", sheet_css["box"] == "hidden", str(sheet_css))
        check("시트본문 세로만 스크롤", "pan-y" in sheet_css["btz"], str(sheet_css))
        check("시트본문 바운스 차단", sheet_css["bob"] == "contain", str(sheet_css))

        await pageD.mouse.wheel(0, 500)
        await pageD.wait_for_timeout(250)
        after_wheel = await pageD.evaluate("window.scrollY")
        check("배경은 따라 스크롤되지 않음", after_wheel == 0, str(after_wheel))
        await pageD.evaluate("document.getElementById('addBody').scrollTop = 240")
        await pageD.wait_for_timeout(150)
        body_scrolled = await pageD.evaluate("document.getElementById('addBody').scrollTop")
        check("시트 본문은 스크롤됨", body_scrolled > 100, str(body_scrolled))

        await pageD.click("#addClose")
        await pageD.wait_for_timeout(350)
        check("닫으면 잠금 해제", await pageD.evaluate(
            "() => !document.body.classList.contains('modal-open')"))
        restored = await pageD.evaluate("window.scrollY")
        check("닫으면 원래 위치", abs(restored - before_y) < 6, f"{restored} vs {before_y}")

        await pageD.click("#addBtn")
        await pageD.wait_for_timeout(250)
        await pageD.keyboard.press("Escape")
        await pageD.wait_for_timeout(300)
        check("Esc로 닫힘", await pageD.is_hidden("#addWrap"))
        await pageD.click("#addBtn")
        await pageD.wait_for_timeout(250)
        await pageD.mouse.click(5, 5)
        await pageD.wait_for_timeout(300)
        check("바깥 눌러 닫힘", await pageD.is_hidden("#addWrap"))

        # ─────────────────────────────────────────────
        print("\n[12] 390 / 1280 가로 넘침 0 · 입력 글자 16px 이상")
        bad390 = await overflow_report(pageD)
        check("390 가로 넘침 0", not bad390, str(bad390))
        bad_fonts = await tiny_font_inputs(pageD)
        check("390 입력 글자 16px 이상", not bad_fonts, str(bad_fonts))

        await pageD.click("#addBtn")
        await pageD.wait_for_timeout(300)
        bad390_sheet = await overflow_report(pageD)
        check("390 추가창 가로 넘침 0", not bad390_sheet, str(bad390_sheet))
        bad_fonts2 = await tiny_font_inputs(pageD)
        check("추가창 입력 글자 16px 이상", not bad_fonts2, str(bad_fonts2))
        add_fields = await pageD.evaluate(
            "() => document.querySelectorAll('#addBody input, #addBody textarea, #addBody select').length")
        check("추가창 입력 6개 이상", add_fields >= 6, str(add_fields))
        await pageD.click("#addClose")
        await pageD.wait_for_timeout(200)

        await pageD.click("#moreBtn")
        await pageD.wait_for_selector("#moreWrap:not([hidden])")
        await pageD.click("#partManageBtn")
        await pageD.wait_for_selector("#partWrap:not([hidden])")
        await pageD.wait_for_timeout(250)
        bad_fonts3 = await tiny_font_inputs(pageD)
        check("파트 관리 입력 16px 이상", not bad_fonts3, str(bad_fonts3))
        bad390_part = await overflow_report(pageD)
        check("390 파트관리 넘침 0", not bad390_part, str(bad390_part))
        await pageD.click("#partClose")
        await pageD.wait_for_timeout(200)
        await ctxD.close()

        ctxE, pageE = await new_page(browser, width=1280, height=900, seed=SEED)
        await goto(pageE, port)
        await pageE.wait_for_timeout(350)
        bad1280 = await overflow_report(pageE)
        check("1280 가로 넘침 0", not bad1280, str(bad1280))
        check("1280 두 칸 레이아웃", await pageE.evaluate(
            "() => getComputedStyle(document.querySelector('.layout')).gridTemplateColumns !== 'none'"))
        check("1280 요약 카드 고정", await pageE.evaluate(
            "() => getComputedStyle(document.querySelector('.side')).position") == "sticky")
        await pageE.screenshot(path=os.path.join(SHOTS, "07_home_1280.png"))
        await ctxE.close()

        # ─────────────────────────────────────────────
        print("\n[13] 오프라인 실행")
        ctxF, pageF = await new_page(browser, seed=SEED)
        await goto(pageF, port)
        try:
            await pageF.evaluate("navigator.serviceWorker.ready.then(r => !!(r && r.active))")
            await pageF.wait_for_timeout(700)
            await ctxF.set_offline(True)
            await pageF.reload(wait_until="domcontentloaded")
            await pageF.wait_for_function("document.documentElement.dataset.ready === '1'", timeout=15000)
            check("오프라인에서도 앱 열림", True)
            check("오프라인에서도 9건", await pageF.locator(".item").count() == 9,
                  str(await pageF.locator(".item").count()))
            check("오프라인에서도 요약", (await pageF.inner_text("#sumTotal")) == grouped(ALL_TOTAL))
        except Exception as exc:
            check("오프라인 실행", False, str(exc))
        finally:
            try:
                await ctxF.set_offline(False)
            except Exception:
                pass
            await ctxF.close()

        # ─────────────────────────────────────────────
        print("\n[15] 추가 코드(#add=) 일괄 담기 · 중복 건너뛰기 · 코드 붙여넣기 · 방어")
        base_url = f"http://127.0.0.1:{port}/index.html"

        async def open_code_link(page, code):
            await page.goto(f"{base_url}#add={code}", wait_until="networkidle")
            await page.wait_for_function("document.documentElement.dataset.ready === '1'")
            await page.wait_for_timeout(320)

        ctxG, pageG = await new_page(browser)
        await open_code_link(pageG, BULK_CODE)
        check("코드 링크로 확인 창", await pageG.is_visible("#bulkWrap"))
        check("확인 창 요약", (await pageG.inner_text("#bulkSummary")) == f"3건 · 월 {won(BULK_TOTAL)}",
              await pageG.inner_text("#bulkSummary"))
        check("미리보기 3줄", await pageG.locator("#bulkList .bulk-row").count() == 3,
              str(await pageG.locator("#bulkList .bulk-row").count()))
        bulk_rows = await pageG.eval_on_selector_all(
            "#bulkList .bulk-row", "els => els.map(e => e.innerText.replace(/\\n/g, ' '))")
        check("미리보기 첫 항목", "테스트 렌탈 A" in bulk_rows[0] and "렌탈·할부" in bulk_rows[0]
              and "매월 10일" in bulk_rows[0], str(bulk_rows))
        check("미리보기 금액", won(12000) in bulk_rows[0] and won(9900) in bulk_rows[1], str(bulk_rows))
        check("출금일 없으면 미정", "출금일 미정" in bulk_rows[2], str(bulk_rows))
        check("확인 창 배경 잠금", await pageG.evaluate(
            "() => document.body.classList.contains('modal-open')"))
        check("확인 창 안내", "지금 적어 둔 0건" in (await pageG.inner_text("#bulkNote")),
              await pageG.inner_text("#bulkNote"))
        check("확인 전에는 아직 0건", await pageG.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1') || '{\"items\":[]}').items.length") == 0)
        check("해시는 읽고 바로 지움", (await pageG.evaluate("() => location.hash")) == "",
              await pageG.evaluate("() => location.hash"))
        await pageG.screenshot(path=os.path.join(SHOTS, "08_bulk_390.png"))
        check("08_bulk_390.png", os.path.getsize(os.path.join(SHOTS, "08_bulk_390.png")) > 20000)
        bad_bulk = await overflow_report(pageG)
        check("확인 창 가로 넘침 0", not bad_bulk, str(bad_bulk))
        bad_bulk_fonts = await tiny_font_inputs(pageG)
        check("확인 창 입력 글자 16px 이상", not bad_bulk_fonts, str(bad_bulk_fonts))

        await pageG.click("#bulkCancel")
        await pageG.wait_for_timeout(300)
        check("취소하면 창 닫힘", await pageG.is_hidden("#bulkWrap"))
        check("취소하면 저장 안 함", await pageG.evaluate("() => localStorage.getItem('fixedcost.v1')") is None)
        check("취소해도 빈 상태", await pageG.is_visible("#emptyState"))

        await open_code_link(pageG, BULK_CODE)
        check("다시 연 링크도 확인 창", await pageG.is_visible("#bulkWrap"))
        await pageG.click("#bulkAdd")
        await pageG.wait_for_timeout(400)
        check("추가 후 창 닫힘", await pageG.is_hidden("#bulkWrap"))
        check("추가 후 3건", await pageG.locator(".item").count() == 3,
              str(await pageG.locator(".item").count()))
        check("추가 후 총합", (await pageG.inner_text("#sumTotal")) == grouped(BULK_TOTAL),
              await pageG.inner_text("#sumTotal"))
        check("추가 토스트", "3건" in (await pageG.inner_text("#toast")), await pageG.inner_text("#toast"))
        check("추가 후 해시 없음", (await pageG.evaluate("() => location.hash")) == "")
        saved = await pageG.evaluate("() => JSON.parse(localStorage.getItem('fixedcost.v1')).items")
        check("추가 3건 저장", len(saved) == 3, str(len(saved)))
        check("파트 id로 담김", [it["partId"] for it in saved] == ["rent", "comm", "living"],
              str([it["partId"] for it in saved]))
        check("파트 이름으로도 풀림", [it["name"] for it in saved][1] == "테스트 구독 B")
        check("출금일 미정 보존", [it for it in saved if it["name"] == "테스트 관리 C"][0]["day"] is None)
        check("만기 보존", [it for it in saved if it["name"] == "테스트 렌탈 A"][0]["maturity"] == "2031-10-16")
        check("추가 후 저장 키", await pageG.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).version") == 1)
        await pageG.screenshot(path=os.path.join(SHOTS, "09_bulk_added_390.png"))
        check("09_bulk_added_390.png", os.path.getsize(os.path.join(SHOTS, "09_bulk_added_390.png")) > 20000)

        # 같은 코드를 다시 열면 중복으로 건너뛴다
        await open_code_link(pageG, BULK_CODE)
        await pageG.click("#bulkAdd")
        await pageG.wait_for_timeout(400)
        check("중복만 있으면 3건 그대로", await pageG.locator(".item").count() == 3,
              str(await pageG.locator(".item").count()))
        check("중복 안내 토스트", "이미" in (await pageG.inner_text("#toast")), await pageG.inner_text("#toast"))
        check("중복이면 총합 그대로", (await pageG.inner_text("#sumTotal")) == grouped(BULK_TOTAL))
        check("중복이면 저장 3건", await pageG.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).items.length") == 3)

        # 일부만 중복
        PART_CODE = add_code(BULK_ITEMS[:1] + [{"name": "테스트 신규 D", "amount": 5000, "day": 5, "partId": "etc"}])
        await open_code_link(pageG, PART_CODE)
        check("부분 중복 확인 창 2건", (await pageG.inner_text("#bulkSummary")) == f"2건 · 월 {won(17000)}",
              await pageG.inner_text("#bulkSummary"))
        await pageG.click("#bulkAdd")
        await pageG.wait_for_timeout(400)
        check("새 항목만 담겨 4건", await pageG.locator(".item").count() == 4,
              str(await pageG.locator(".item").count()))
        part_toast = await pageG.inner_text("#toast")
        check("추가·건너뜀 함께 안내", "1건" in part_toast and "건너뛰" in part_toast, part_toast)
        check("부분 중복 후 총합", (await pageG.inner_text("#sumTotal")) == grouped(BULK_TOTAL + 5000))

        # 더보기 안에서 코드 붙여넣기
        await pageG.click("#moreBtn")
        await pageG.wait_for_selector("#moreWrap:not([hidden])")
        await pageG.wait_for_timeout(200)
        check("더보기에 코드 칸", await pageG.is_visible("#codeInput"))
        await pageG.fill("#codeInput", f"{base_url}#add={PASTE_CODE}")
        await pageG.click("#codeLoad")
        await pageG.wait_for_timeout(400)
        check("붙여넣기로 확인 창", await pageG.is_visible("#bulkWrap"))
        check("붙여넣기 요약 2건", (await pageG.inner_text("#bulkSummary")) == f"2건 · 월 {won(PASTE_TOTAL)}",
              await pageG.inner_text("#bulkSummary"))
        check("붙여넣기 후 코드 칸 비움", (await pageG.input_value("#codeInput")) == "",
              await pageG.input_value("#codeInput"))
        await pageG.click("#bulkAdd")
        await pageG.wait_for_timeout(400)
        check("붙여넣기로 담아 6건", await pageG.locator(".item").count() == 6,
              str(await pageG.locator(".item").count()))
        paste_toast = await pageG.inner_text("#toast")
        check("붙여넣기 토스트", "2건" in paste_toast, paste_toast)
        check("붙여넣기 후 총합", (await pageG.inner_text("#sumTotal")) == grouped(BULK_TOTAL + 5000 + PASTE_TOTAL),
              await pageG.inner_text("#sumTotal"))

        # 깨진 코드 · 백업 파일을 코드로 붙이는 실수
        await pageG.click("#moreBtn")
        await pageG.wait_for_selector("#moreWrap:not([hidden])")
        await pageG.fill("#codeInput", "이상한 코드 #add=not-a-real-code")
        await pageG.click("#codeLoad")
        await pageG.wait_for_timeout(350)
        check("깨진 코드는 창 안 뜸", await pageG.is_hidden("#bulkWrap"))
        check("깨진 코드 토스트", "읽지 못" in (await pageG.inner_text("#toast")), await pageG.inner_text("#toast"))
        check("깨진 코드 후 6건", await pageG.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).items.length") == 6)

        await pageG.fill("#codeInput", "add=" + base64.urlsafe_b64encode("백업 아님".encode("utf-8")).decode("ascii").rstrip("="))
        await pageG.click("#codeLoad")
        await pageG.wait_for_timeout(350)
        check("JSON 아닌 코드 거절", await pageG.is_hidden("#bulkWrap"))
        await pageG.fill("#codeInput", "add=" + add_code([]))
        await pageG.click("#codeLoad")
        await pageG.wait_for_timeout(350)
        check("빈 목록 코드 거절", await pageG.is_hidden("#bulkWrap"))
        await pageG.fill("#codeInput", "")
        await pageG.click("#codeLoad")
        await pageG.wait_for_timeout(300)
        check("빈 칸 안내", "붙여넣" in (await pageG.inner_text("#toast")), await pageG.inner_text("#toast"))
        await pageG.wait_for_timeout(2300)
        await pageG.eval_on_selector("#codeInput", "el => el.scrollIntoView({ block: 'center' })")
        await pageG.wait_for_timeout(350)
        await pageG.screenshot(path=os.path.join(SHOTS, "10_more_390.png"))
        check("10_more_390.png", os.path.getsize(os.path.join(SHOTS, "10_more_390.png")) > 15000)
        await pageG.click("#moreClose")
        await pageG.wait_for_timeout(250)
        await ctxG.close()

        # 기존 내역이 있는 사람이 링크를 여는 경우
        ctxH, pageH = await new_page(browser, seed=SEED)
        await open_code_link(pageH, BULK_CODE)
        check("기존 내역 확인 창", await pageH.is_visible("#bulkWrap"))
        check("기존 내역 안내", "지금 적어 둔 9건" in (await pageH.inner_text("#bulkNote")),
              await pageH.inner_text("#bulkNote"))
        await pageH.click("#bulkAdd")
        await pageH.wait_for_timeout(450)
        check("기존 9건 + 3건 = 12건", await pageH.locator(".item").count() == 12,
              str(await pageH.locator(".item").count()))
        check("기존 내역 합계", (await pageH.inner_text("#sumTotal")) == grouped(ALL_TOTAL + BULK_TOTAL),
              await pageH.inner_text("#sumTotal"))
        await ctxH.close()

        # 깨진 해시로 앱을 열어도 그대로 뜬다
        ctxI, pageI = await new_page(browser)
        await pageI.goto(f"{base_url}#add=not-a-real-code", wait_until="networkidle")
        await pageI.wait_for_function("document.documentElement.dataset.ready === '1'")
        await pageI.wait_for_timeout(300)
        check("깨진 해시에도 앱 열림", await pageI.is_visible("#emptyAdd"))
        check("깨진 해시엔 확인 창 없음", await pageI.is_hidden("#bulkWrap"))
        check("깨진 해시 안내 토스트", "읽지 못" in (await pageI.inner_text("#toast")), await pageI.inner_text("#toast"))
        await ctxI.close()

        # ─────────────────────────────────────────────
        print("\n[16] 묶음(그룹) 자동 인식 · 묶음 합계 · 기본 접힘 · 펼치기/접기")
        ctxJ, pageJ = await new_page(browser, seed=GROUP_SEED)
        await goto(pageJ, port)
        await pageJ.wait_for_timeout(320)

        check("자동 묶음 하나", await pageJ.locator("#itemList .item-group").count() == 1,
              str(await pageJ.locator("#itemList .item-group .group-name").all_inner_texts()))
        check("묶음 이름은 메모 앞부분", (await pageJ.inner_text(".item-group .group-name")).strip() == GROUP_NAME)
        check("묶음 7건 배지", (await pageJ.inner_text(".item-group .group-count")).strip() == "7건",
              await pageJ.inner_text(".item-group .group-count"))
        check("묶음 합계 계산", (await pageJ.inner_text(".item-group .group-sum")) == won(GROUP_TOTAL),
              f"{await pageJ.inner_text('.item-group .group-sum')} vs {won(GROUP_TOTAL)}")
        gmeta = await pageJ.inner_text(".item-group .group-meta")
        check("묶음 파트·대표 출금일", "렌탈·할부" in gmeta and "10일" in gmeta, gmeta)
        check("기본은 접힘", await pageJ.is_hidden(".item-group .group-body"))
        check("접힘 표시 펼치기 ▾", (await pageJ.inner_text(".item-group .group-toggle")).strip() == "펼치기 ▾",
              await pageJ.inner_text(".item-group .group-toggle"))
        check("접힘 aria-expanded=false",
              (await pageJ.get_attribute(".item-group .group-head", "aria-expanded")) == "false")
        check("접힌 동안 내부 항목 안 보임",
              await pageJ.locator("#itemList .group-body .item").first.is_visible() is False)
        check("목록은 개별 카드만(14장)", await pageJ.locator("#itemList > li.item").count() == GROUP_SINGLES,
              str(await pageJ.locator("#itemList > li.item").count()))
        check("저장 항목 수는 그대로", await pageJ.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).items.length") == len(GROUP_SEED))
        check("전체 합계 불변(묶어도 그대로)", (await pageJ.inner_text("#sumTotal")) == grouped(GROUP_SEED_TOTAL),
              f"{await pageJ.inner_text('#sumTotal')} vs {grouped(GROUP_SEED_TOTAL)}")
        check("1건짜리 메모는 묶지 않음", await pageJ.locator("#itemList > li.item", has_text="테스트 단독 항목").count() == 1)
        check("카드 이름 메모는 묶지 않음", await pageJ.locator("#itemList .item-group", has_text="테스트카드").count() == 0)
        check("같은 카드 메모 2건도 개별",
              await pageJ.locator("#itemList > li.item", has_text="테스트 알뜰폰").count() == 1
              and await pageJ.locator("#itemList > li.item", has_text="테스트 실비").count() == 1)
        check("묶음 정렬 순서", await _rows(pageJ) == expected_rows(GROUP_SEED, "day"),
              f"{await _rows(pageJ)} vs {expected_rows(GROUP_SEED, 'day')}")

        await to_top(pageJ)
        await pageJ.screenshot(path=os.path.join(SHOTS, "16_group_collapsed_390.png"))
        check("16_group_collapsed_390.png",
              os.path.getsize(os.path.join(SHOTS, "16_group_collapsed_390.png")) > 30000)

        await pageJ.click(".item-group .group-head")
        await pageJ.wait_for_timeout(320)
        check("탭하면 펼짐", await pageJ.is_visible(".item-group .group-body"))
        check("펼침 aria-expanded=true",
              (await pageJ.get_attribute(".item-group .group-head", "aria-expanded")) == "true")
        check("펼침 표시 접기 ▴", (await pageJ.inner_text(".item-group .group-toggle")).strip() == "접기 ▴",
              await pageJ.inner_text(".item-group .group-toggle"))
        inner_ids = await pageJ.eval_on_selector_all(
            "#itemList .group-body .item", "els => els.map(e => e.dataset.id)")
        check("펼치면 내부 7건", len(inner_ids) == 7, str(inner_ids))
        check("내부는 금액 높은 순", inner_ids[:2] == ["grp-2", "grp-1"], str(inner_ids))
        inner_text = await pageJ.inner_text("#itemList .group-body")
        day_badges = await pageJ.eval_on_selector_all(
            "#itemList .group-body .day-badge", "els => els.map(e => e.innerText.replace(/\\n/g, ''))")
        check("내부에 이름·금액·출금일",
              "테스트 구독 기기 B" in inner_text and won(23000) in inner_text
              and day_badges and all(b == "10일" for b in day_badges),
              f"{inner_text[:80]} / {day_badges}")
        check("내부에 만기 D-day", "만기" in inner_text, inner_text[:160])
        check("내부에 수정·삭제 버튼",
              await pageJ.locator("#itemList .group-body .item-edit").count() == 7
              and await pageJ.locator("#itemList .group-body .item-del").count() == 7)
        check("펼침 상태 저장", await pageJ.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1'))."
            "ui.expandedGroups['" + GROUP_NAME + "'] === true"))
        await to_top(pageJ)
        await pageJ.screenshot(path=os.path.join(SHOTS, "17_group_expanded_390.png"))
        check("17_group_expanded_390.png",
              os.path.getsize(os.path.join(SHOTS, "17_group_expanded_390.png")) > 30000)

        await pageJ.reload(wait_until="networkidle")
        await pageJ.wait_for_function("document.documentElement.dataset.ready === '1'")
        await pageJ.wait_for_timeout(280)
        check("새로고침해도 펼침 유지", await pageJ.is_visible(".item-group .group-body"))
        check("새로고침 뒤 내부 7건", await pageJ.locator("#itemList .group-body .item").count() == 7)

        await pageJ.click(".item-group .group-head")
        await pageJ.wait_for_timeout(280)
        check("다시 탭하면 접힘", await pageJ.is_hidden(".item-group .group-body"))
        check("접힘 상태 저장(키 지움)", await pageJ.evaluate(
            "() => !JSON.parse(localStorage.getItem('fixedcost.v1'))."
            "ui.expandedGroups['" + GROUP_NAME + "']"))

        # ─────────────────────────────────────────────
        print("\n[17] 펼친 묶음 안에서 수정·삭제 · 직접 묶음 지정 · 혼합 파트")
        lg_group = pageJ.locator("#itemList .item-group", has_text=GROUP_NAME)
        if await lg_group.locator(".group-body").is_hidden():
            await lg_group.locator(".group-head").click()
            await pageJ.wait_for_timeout(280)
        await pageJ.click('[data-edit="grp-2"]')
        await pageJ.wait_for_selector("#addWrap:not([hidden])")
        await pageJ.wait_for_timeout(240)
        check("묶음 안 항목 수정 열림", (await pageJ.input_value("#fName")) == "테스트 구독 기기 B")
        check("수정 창에 묶음 칸", await pageJ.is_visible("#fGroup"))
        check("직접 적은 묶음은 비어 있음", (await pageJ.input_value("#fGroup")) == "")
        await pageJ.fill("#fAmount", "30000")
        await pageJ.click("#addSave")
        await pageJ.wait_for_timeout(340)
        check("수정 뒤 묶음 합계", (await pageJ.inner_text(".item-group .group-sum")) == won(GROUP_TOTAL + 7000),
              await pageJ.inner_text(".item-group .group-sum"))
        check("수정 뒤에도 펼침 유지", await pageJ.is_visible(".item-group .group-body"))
        check("수정 뒤 전체 합계", (await pageJ.inner_text("#sumTotal")) == grouped(GROUP_SEED_TOTAL + 7000),
              await pageJ.inner_text("#sumTotal"))

        await pageJ.click('[data-del="grp-5"]')
        await pageJ.wait_for_timeout(240)
        check("묶음 안 삭제 확인 창", await pageJ.is_visible("#confirmWrap"))
        await pageJ.click("#confirmOk")
        await pageJ.wait_for_timeout(340)
        check("묶음 안에서 삭제", await pageJ.locator("#itemList .group-body .item").count() == 6,
              str(await pageJ.locator("#itemList .group-body .item").count()))
        check("삭제 뒤 건수 배지", (await pageJ.inner_text(".item-group .group-count")).strip() == "6건")
        check("삭제 뒤 묶음 합계",
              (await pageJ.inner_text(".item-group .group-sum")) == won(GROUP_TOTAL + 7000 - 15000))
        check("삭제 뒤 전체 합계",
              (await pageJ.inner_text("#sumTotal")) == grouped(GROUP_SEED_TOTAL + 7000 - 15000))

        for name, amount in [("테스트 새 보험 A", "4000"), ("테스트 새 보험 B", "6000")]:
            await pageJ.click("#addBtn")
            await pageJ.wait_for_selector("#addWrap:not([hidden])")
            await pageJ.wait_for_timeout(220)
            await pageJ.fill("#fName", name)
            await pageJ.fill("#fGroup", "테스트 보험")
            await pageJ.fill("#fAmount", amount)
            await pageJ.click("#addSave")
            await pageJ.wait_for_timeout(320)

        direct = pageJ.locator("#itemList .item-group", has_text="테스트 보험")
        check("직접 지정한 묶음 생김", await direct.count() == 1, str(await direct.count()))
        check("직접 묶음 2건", (await direct.first.locator(".group-count").inner_text()).strip() == "2건")
        check("직접 묶음 합계", (await direct.first.locator(".group-sum").inner_text()) == won(10000))
        check("새 묶음도 기본 접힘", await direct.first.locator(".group-body").is_hidden())
        check("묶음 이름 저장", await pageJ.evaluate(
            "() => JSON.parse(localStorage.getItem('fixedcost.v1')).items"
            ".filter(i => i.group === '테스트 보험').length") == 2)

        await pageJ.click('[data-edit="grp-free"]')
        await pageJ.wait_for_selector("#addWrap:not([hidden])")
        await pageJ.wait_for_timeout(220)
        await pageJ.fill("#fGroup", "테스트 보험")
        await pageJ.click("#addSave")
        await pageJ.wait_for_timeout(340)
        direct = pageJ.locator("#itemList .item-group", has_text="테스트 보험")
        check("기존 항목에 묶음 지정", (await direct.first.locator(".group-count").inner_text()).strip() == "3건",
              await direct.first.locator(".group-count").inner_text())
        check("혼합 파트 표시", "여러 파트" in (await direct.first.locator(".group-meta").inner_text()),
              await direct.first.locator(".group-meta").inner_text())
        check("기존 항목 합류 뒤 합계",
              (await pageJ.inner_text("#sumTotal")) == grouped(GROUP_SEED_TOTAL + 7000 - 15000 + 10000),
              await pageJ.inner_text("#sumTotal"))

        await direct.first.locator(".group-head").click()
        await pageJ.wait_for_timeout(300)
        await pageJ.click('[data-open="grp-free"]')
        await pageJ.wait_for_selector("#detailWrap:not([hidden])")
        await pageJ.wait_for_timeout(220)
        detail_text = await pageJ.inner_text("#detailBody")
        check("상세에 묶음 표시", "묶음" in detail_text and "테스트 보험" in detail_text, detail_text[:200])
        check("상세에 직접 묶음 표시", "직접 묶음" in detail_text, detail_text[:200])
        await pageJ.click("#detailClose")
        await pageJ.wait_for_timeout(240)

        if await lg_group.locator(".group-body").is_hidden():
            await lg_group.locator(".group-head").click()
            await pageJ.wait_for_timeout(280)
        await pageJ.click('[data-open="grp-1"]')
        await pageJ.wait_for_selector("#detailWrap:not([hidden])")
        await pageJ.wait_for_timeout(200)
        auto_text = await pageJ.inner_text("#detailBody")
        check("상세에 자동 묶음 표시", "메모 앞부분으로 묶임" in auto_text, auto_text[:200])
        await pageJ.click("#detailClose")
        await pageJ.wait_for_timeout(220)

        # ─────────────────────────────────────────────
        print("\n[18] 묶음 정렬(결제일·금액·만기·이름) · 탭 필터 · 화면 넘침")
        await pageJ.select_option("#sortSelect", "amount")
        await pageJ.wait_for_timeout(280)
        amount_labels = await _rows(pageJ)
        current_items = await _items(pageJ)
        check("금액 순에서 묶음은 합계로 정렬", amount_labels == expected_rows(current_items, "amount"),
              f"{amount_labels} vs {expected_rows(current_items, 'amount')}")
        amount_keys = row_keys(current_items, amount_labels, "amount")
        check("금액 순서 단조 증가", amount_keys == sorted(amount_keys), str(amount_keys))

        await pageJ.select_option("#sortSelect", "name")
        await pageJ.wait_for_timeout(280)
        name_sorted = await pageJ.evaluate("""() => {
          const names = Array.from(document.querySelectorAll('#itemList > li')).map((el) =>
            el.dataset.group || (el.querySelector('.item-name') || {}).textContent || '');
          return names.every((n, i) => i === 0 || names[i - 1].localeCompare(n, 'ko') <= 0);
        }""")
        check("이름 순에서 묶음 이름으로 정렬", name_sorted)

        await pageJ.select_option("#sortSelect", "maturity")
        await pageJ.wait_for_timeout(280)
        mat_labels = await _rows(pageJ)
        mat_items = await _items(pageJ)
        mat_keys = row_keys(mat_items, mat_labels, "maturity")
        check("만기 순에서 묶음은 가장 이른 만기", mat_keys == sorted(mat_keys), str(mat_keys[:4]))
        check("만기 순서 카드 수(묶음은 한 장)", len(mat_labels) == len(expected_rows(mat_items)),
              f"{len(mat_labels)} vs {len(expected_rows(mat_items))}")

        await pageJ.select_option("#sortSelect", "day")
        await pageJ.wait_for_timeout(280)
        await pageJ.click('#partTabs [data-part="rent"]')
        await pageJ.wait_for_timeout(300)
        check("렌탈 탭에서도 묶음 유지", await pageJ.locator("#itemList .item-group").count() == 1)
        check("렌탈 탭 묶음 6건",
              (await pageJ.inner_text("#itemList .item-group .group-count")).strip() == "6건",
              await pageJ.inner_text("#itemList .item-group .group-count"))
        await pageJ.click('#partTabs [data-part="comm"]')
        await pageJ.wait_for_timeout(300)
        check("다른 탭엔 묶음 없음", await pageJ.locator("#itemList .item-group").count() == 0)
        await pageJ.click('#partTabs [data-part="all"]')
        await pageJ.wait_for_timeout(300)

        bad_group_390 = await overflow_report(pageJ)
        check("390 묶음 화면 가로 넘침 0", not bad_group_390, str(bad_group_390))
        bad_group_fonts = await tiny_font_inputs(pageJ)
        check("390 묶음 화면 입력 16px 이상", not bad_group_fonts, str(bad_group_fonts))

        await pageJ.click("#addBtn")
        await pageJ.wait_for_selector("#addWrap:not([hidden])")
        await pageJ.wait_for_timeout(260)
        check("추가 창에 묶음 입력 16px", await pageJ.evaluate(
            "() => parseFloat(getComputedStyle(document.getElementById('fGroup')).fontSize) >= 16"))
        await pageJ.screenshot(path=os.path.join(SHOTS, "18_group_add_390.png"))
        check("18_group_add_390.png",
              os.path.getsize(os.path.join(SHOTS, "18_group_add_390.png")) > 20000)
        await pageJ.click("#addClose")
        await pageJ.wait_for_timeout(220)
        await ctxJ.close()

        ctxK, pageK = await new_page(browser, width=1280, height=900, seed=GROUP_SEED)
        await goto(pageK, port)
        await pageK.wait_for_timeout(320)
        bad_group_1280 = await overflow_report(pageK)
        check("1280 묶음 화면 가로 넘침 0", not bad_group_1280, str(bad_group_1280))
        await pageK.click(".item-group .group-head")
        await pageK.wait_for_timeout(300)
        await pageK.screenshot(path=os.path.join(SHOTS, "19_group_1280.png"))
        check("19_group_1280.png", os.path.getsize(os.path.join(SHOTS, "19_group_1280.png")) > 30000)
        await ctxK.close()

        await browser.close()

    # ─────────────────────────────────────────────
    print("\n[14] 콘솔 오류 · 외부 전송")
    check("콘솔 오류 0", not ERRORS, str(ERRORS[:5]))
    check("외부 전송 0", not EXTERNAL, str(EXTERNAL[:5]))

    print("\n" + "─" * 58)
    print(f"통과 {len(PASS)} · 실패 {len(FAIL)}")
    if FAIL:
        print("\n실패 목록:")
        for f in FAIL:
            print(" -", f)
    print("스크린샷:", SHOTS)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
