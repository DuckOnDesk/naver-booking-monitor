"""네이버 예약 자동 예약(취소표 잡기) 모듈.

check_booking.py가 예약 가능 슬롯을 감지하면 이 모듈로 실제 예약을 시도한다.
Playwright로 예약 페이지에 로그인 쿠키를 실어 접속 → 날짜 선택 → 시간 선택
→ 인원 확인 → 동의/확정 버튼 클릭까지 자동 진행.

날짜 안전장치: 요청한 날짜를 달력에서 확실히 고르지 못하면 시간 선택으로 넘어가지
않고 즉시 실패로 끝낸다. 확정 화면의 날짜 표기도 한 번 더 대조한다 — 예약이 안 되는
것보다 엉뚱한 날짜가 예약되는 쪽이 훨씬 나쁘기 때문이다.

계정 환경변수 (여러 계정 지원):
  COOKIES_BUNDLE_JSON                  naver_sync와 같은 쿠키 묶음 ({"아이디": storage_state, ...}).
                                       있으면 이것을 우선 쓴다 — naver_sync가 매일 실제로 로그인에
                                       쓰는 쿠키라 살아 있는지 늘 확인되기 때문이다.
  COOKIES_BUNDLE_ORDER                 (선택) 묶음 계정의 번호 순서, 쉼표 구분 (예: "betty,hye,gogo")
                                       없으면 묶음에 들어 있는 순서대로 계정1, 계정2, …
  NAVER_COOKIES_1 ~ NAVER_COOKIES_5   (묶음이 없을 때) 계정별 로그인 쿠키 문자열 (NID_AUT, NID_SES 포함)
  NAVER_COOKIES                        (하위 호환) 계정1로 취급
선택 환경변수:
  AUTO_BOOK_DRY_RUN     "1"이면 최종 확정 버튼 직전까지만 진행 (테스트용)
  AUTO_BOOK_CHROMIUM    chromium 실행 파일 경로 override (로컬 테스트용)
  AUTO_BOOK_SHOTS       스크린샷 정책: fail(기본, 실패·완료만) | all(단계별 전부) | off
  AUTO_BOOK_BLOCK_ASSETS "0"이면 이미지/폰트/트래커 차단 끔 (기본 켬 — 페이지 로딩 단축)
  AUTO_BOOK_DEBUG_DOM   "1"이면 실패 시 DOM 덤프를 매번 남김 (기본: 프로세스당 1회)

결과는 dict로 반환:
  {"success": bool, "message": str, "booked_time": str|None,
   "dry_run": bool, "screenshots": [경로...]}
"""

import base64
import binascii
import gzip
import json
import os
import re
import threading
import time as time_mod
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

SHOT_DIR = Path(__file__).parent / "auto_book_shots"

# 예약 완료로 판정하는 텍스트/URL 패턴
# (네이버 완료 페이지는 "예약이 확정되었습니다" + "예약번호 …"로 표시됨)
#
# 여기가 헐거우면 피해가 크다. 완료로 오판하면 그 자리에서 확정 버튼을 안 누르고
# 끝내는 데다, 성공 기록이 남아 이후 자동예약이 통째로 멈춘다.
#   2026-08-11 TFT 스탬프투어: '다음'을 누르자 예약자 정보 입력 화면
#   (…/items/7845950/confirmation)으로 넘어갔을 뿐인데 URL의 'confirmation'이
#   아래 목록의 'confirm'에 부분일치해 "예약 완료"로 기록됐다.
# 그래서 URL은 경로에서만, 그것도 경로 조각을 통째로 맞춰본다. 확인/동의 단계
# (confirmation·agreement 등)는 완료가 아니므로 어떤 패턴에도 걸리면 안 된다.
# 공백을 지운 뒤 비교한다 ("예약이 완료" → "예약이완료").
# 문장형만 넣는다 — 단계 표시줄의 '예약완료'나 버튼의 '예약 확정' 같은 조각은
# 확인 화면에도 그대로 떠 있어서 완료 신호가 될 수 없다.
_SUCCESS_TEXT = [
    "예약이완료", "예약완료되었", "신청이완료", "예약신청이완료",
    "예약이확정", "예약확정되었", "결제가완료", "예약이접수", "예약해주셔서",
]
_SUCCESS_PATH_RE = re.compile(
    r"/(?:bookings/\d+|booking-?complete|completed?|done|receipt)(?:/|$)"
)
# 완료 근거를 브라우저 안에서 한 번에 뽑는다 (문구 + 예약번호)
_SUCCESS_JS = """(pats) => {
    const raw = document.body ? document.body.textContent || '' : '';
    // 번호는 원문에서 뽑는다 — 공백을 지운 뒤 찾으면 뒷줄 숫자까지 붙어 나온다
    const m = raw.match(/예약\\s*번호\\s*[:.]?\\s*([0-9]{4,})/);
    const t = raw.replace(/\\s+/g, '');
    return {text: pats.find(p => t.includes(p)) || '', no: m ? m[1] : ''};
}"""

# 단계 진행 버튼 후보 (우선순위 순)
_NEXT_BUTTON_TEXTS = ["동의하고 예약", "예약하기", "바로예약", "예약 신청", "신청하기", "다음", "확인"]
_FINAL_BUTTON_TEXTS = ["동의하고 예약", "결제하기", "예약 신청", "예약하기", "신청하기", "다음", "확인"]

# CTA로 오인하면 안 되는 버튼 — 클래스에 포함되면 제외
#   tab: 예약하기/상세정보/리뷰 탭 (제출 버튼 아님)
#   btn_time/calendar/count: 시간·날짜·수량 컨트롤
#   alert/btn_top/anchor: 알림받기/맨위로/로그인 등
_CTA_EXCLUDE_CLASS = ("tab", "disable", "dimmed", "btn_time", "calendar",
                      "count__", "btn_top", "alert", "footer__anchor")
# 텍스트에 포함되면 제외 (알림받기 등)
_CTA_EXCLUDE_TEXT = ("알림받기", "상세정보", "리뷰", "맨위로", "로그인", "수량")

KST = timezone(timedelta(hours=9))

# 취소표는 몇 초 만에 사라지므로 속도가 곧 성공률이다. 아래 상수들은
# "느려서 놓치는" 구간(전체 페이지 렌더 대기, 고정 sleep, 불필요한 스크린샷)을
# 줄이기 위한 것으로, 모두 조건 확인 후 즉시 진행하는 형태다.

# 스크린샷 정책 — 전체 페이지 캡처는 장당 1~2초라 단계별로 찍으면 그것만 10초가 된다.
SHOT_MODE = os.environ.get("AUTO_BOOK_SHOTS", "fail").strip().lower()
# 예약 흐름에 필요 없는 리소스 (이미지·폰트·광고/로그 수집)는 아예 받지 않는다.
BLOCK_ASSETS = os.environ.get("AUTO_BOOK_BLOCK_ASSETS", "1").strip() not in ("0", "false", "no")
_BLOCKED_TYPES = {"image", "media", "font"}
_BLOCKED_URL_PARTS = (
    "google-analytics", "googletagmanager", "doubleclick", "googlesyndication",
    "facebook.net", "connect.facebook", "criteo", "adsystem", "adservice",
    "wcs.naver.net", "nlog.naver.com", "siape.veta.naver.com", "ssl.pstatic.net/tveta",
)
# 시간대/달력 UI가 그려졌는지 판단하는 셀렉터 (고정 sleep 대신 이게 보이면 바로 진행)
_TIME_UI_SELECTOR = '[class*=time i] button, [class*=time i] a, li button:has-text(":")'
_CALENDAR_SELECTOR = '[class*=calendar i], [class*=Calendar]'

_dom_dumped = False   # DOM 덤프는 진단용이라 계정마다 반복할 필요가 없다


# 오픈 대기 예약은 계정마다 스레드 하나로 동시에 돈다 → 로그·스크린샷에 계정을 붙인다
_tls = threading.local()


def _log(msg: str) -> None:
    acct = getattr(_tls, "acct", "")
    print(f"  [자동예약{' ' + acct if acct else ''}] {msg}", flush=True)


def _shot(page, tag: str, shots: list, always: bool = False) -> None:
    """스크린샷 저장. always=True(실패·완료 시점)가 아니면 AUTO_BOOK_SHOTS=all일 때만."""
    if SHOT_MODE == "off" or (SHOT_MODE != "all" and not always):
        return
    try:
        SHOT_DIR.mkdir(exist_ok=True)
        acct = getattr(_tls, "acct", "")
        path = SHOT_DIR / (f"{datetime.now(KST).strftime('%m%d_%H%M%S')}_{tag}"
                           + (f"_{acct}" if acct else "") + ".png")
        page.screenshot(path=str(path), full_page=True)
        shots.append(str(path))
    except Exception:
        pass


def _install_fast_routes(context) -> None:
    """예약에 필요 없는 리소스를 차단해 페이지 로딩을 앞당긴다.

    CSS·JS는 그대로 둔다 (버튼 표시/활성 판정이 스타일에 걸려 있어서 끊으면 위험).
    """
    if not BLOCK_ASSETS:
        return

    def handler(route):
        try:
            req = route.request
            if req.resource_type in _BLOCKED_TYPES or any(p in req.url for p in _BLOCKED_URL_PARTS):
                route.abort()
                return
            route.continue_()
        except Exception:
            try:
                route.continue_()
            except Exception:
                pass

    try:
        context.route("**/*", handler)
    except Exception as exc:
        _log(f"리소스 차단 설정 실패(무시하고 진행): {exc}")


def _wait_any(page, selector: str, timeout_ms: int) -> bool:
    """selector가 하나라도 붙으면 즉시 True. 없으면 timeout까지 기다렸다 False."""
    try:
        page.wait_for_selector(selector, timeout=timeout_ms, state="attached")
        return True
    except Exception:
        return False


# 예약 UI가 "실제로 그려졌는지" 판정하는 스크립트.
#   - 껍데기만 있는 <div class="calendar_area"></div>는 SSR HTML에 처음부터 들어 있어서
#     요소 부착(attached)만 기다리면 0초에 통과해 버린다. 실제로 그것 때문에
#     달력이 비어 있는 상태로 진행해 "달력 없음 → 시간대 없음"으로 3초 만에 실패했다.
#   - 그래서 날짜 칸(숫자 셀) 또는 시간대 버튼이 눈에 보일 때까지 기다린다.
_JS_UI_READY = r"""() => {
    const txt = (el) => (el.textContent || '').replace(/\s+/g, ' ').trim();
    const visible = (el) => el.getClientRects().length > 0;
    let days = 0;
    for (const el of document.querySelectorAll(
            '[class*="calendar" i] button,[class*="calendar" i] td,[class*="calendar" i] li')) {
        if (/^\d{1,2}$/.test(txt(el)) || /^\d{1,2}$/.test(txt(el.firstElementChild || el))) {
            if (visible(el)) days++;
        }
    }
    let times = 0;
    for (const el of document.querySelectorAll('button,a,li')) {
        if (/\d{1,2}\s*:\s*\d{2}/.test(txt(el)) && visible(el)) times++;
    }
    return {days, times, ready: days >= 10 || times >= 1};
}"""


def _wait_booking_ui(page, timeout_ms: int = 8000) -> bool:
    """달력 날짜 칸이나 시간대 버튼이 실제로 그려질 때까지 기다린다 (준비되면 즉시 반환)."""
    def ready() -> bool:
        try:
            return bool((page.evaluate(_JS_UI_READY) or {}).get("ready"))
        except Exception:
            return False

    if _poll_until(page, ready, timeout_ms, 150):
        return True
    # 구조가 다른 페이지(달력·시간대가 없는 단일 상품 등)일 수 있으므로 실패로 끊지는 않는다
    _log(f"예약 UI가 {timeout_ms / 1000:.0f}초 안에 그려지지 않음 — 현재 상태로 계속 진행")
    return False


# 오픈 전 안내 화면 문구 ("오늘 오후 5시 00분 예약오픈", "현재 티켓 오픈 준비 중입니다")
_JS_NOT_OPEN = r"""() => /예약\s*오픈|오픈\s*준비|오픈\s*예정/.test(document.body ? document.body.innerText : '')"""


def _wait_open(page, start_url: str, cap_sec: float = 45.0) -> bool:
    """오픈 시각 직후 예약 화면(달력·시간대)이 그려질 때까지 새로고침한다.

    오픈 전 페이지는 달력 없이 "예약오픈" 안내만 그린다. 서버 시계와 러너 시계가
    조금만 어긋나도 정각에 연 페이지가 아직 안내 화면일 수 있어서, 화면이 열릴
    때까지 짧게 다시 불러온다. 화면이 열리면 True, cap_sec 안에 안 열리면 False.
    """
    deadline = time_mod.time() + cap_sec
    reloads = 0
    while True:
        seen = {"st": None}

        def state() -> bool:
            try:
                if (page.evaluate(_JS_UI_READY) or {}).get("ready"):
                    seen["st"] = "open"
                elif page.evaluate(_JS_NOT_OPEN):
                    seen["st"] = "not_open"
            except Exception:
                pass
            return seen["st"] is not None

        _poll_until(page, state, 3000, 100)
        if seen["st"] == "open":
            if reloads:
                _log(f"예약 화면 열림 (새로고침 {reloads}회)")
            return True
        if time_mod.time() >= deadline:
            return False
        page.wait_for_timeout(300)
        try:
            page.goto(start_url, wait_until="domcontentloaded", timeout=15000)
        except Exception as exc:
            _log(f"오픈 대기 새로고침 실패(계속): {exc}")
        reloads += 1


# 계정번호 → 묶음의 아이디 (로그에 "계정1(betty)"처럼 남기기 위함)
ACCOUNT_NAMES: dict = {}
# 웹(autobook.html)에서 붙인 별명 {번호: "betty"}. 있으면 로그에 아이디 대신 이걸 쓴다.
ACCOUNT_NICKNAMES: dict = {}


def _bundle_accounts() -> list:
    """COOKIES_BUNDLE_JSON(naver_sync 형식)에서 [(번호, 쿠키 목록, 아이디)]를 만든다."""
    raw = os.environ.get("COOKIES_BUNDLE_JSON", "").strip()
    if not raw:
        return []
    # naver_sync의 prepare_secrets.py는 값을 gzip → base64로 싸서 올린다
    # (PowerShell 파이프가 한글을 깨뜨리고, 원문은 시크릿 한도에 가깝다). 원문 JSON도 받는다.
    if not raw.lstrip("\ufeff").startswith("{"):
        try:
            blob = base64.b64decode(raw, validate=True)
            if blob[:2] == b"\x1f\x8b":
                blob = gzip.decompress(blob)
            raw = blob.decode("utf-8")
        except (binascii.Error, ValueError, OSError):
            pass
    try:
        bundle = json.loads(raw.lstrip("\ufeff"))
    except ValueError:
        _log("COOKIES_BUNDLE_JSON 파싱 실패 — NAVER_COOKIES_1~5로 대체")
        return []
    if not isinstance(bundle, dict):
        return []
    order = [x.strip() for x in os.environ.get("COOKIES_BUNDLE_ORDER", "").split(",") if x.strip()]
    names = [n for n in order if n in bundle] + [n for n in bundle if n not in order]
    out = []
    for name in names[:5]:
        state = bundle[name]
        cookies = state.get("cookies") if isinstance(state, dict) else state
        if isinstance(cookies, list) and cookies:
            out.append((len(out) + 1, cookies, name))
    return out


def get_accounts(priority: list | None = None) -> list:
    """사용 가능한 (계정번호, 쿠키) 목록. priority가 주어지면 그 순서·그 계정만 사용.

    COOKIES_BUNDLE_JSON이 있으면 그 계정들(쿠키는 목록), 없으면 NAVER_COOKIES_1~5
    (쿠키는 문자열), 그것도 없으면 NAVER_COOKIES를 계정 1로 취급."""
    accounts = []
    bundle = _bundle_accounts()
    if bundle:
        ACCOUNT_NAMES.clear()
        for i, cookies, name in bundle:
            ACCOUNT_NAMES[i] = name
            accounts.append((i, cookies))
    else:
        for i in range(1, 6):
            c = os.environ.get(f"NAVER_COOKIES_{i}", "").strip()
            if c:
                accounts.append((i, c))
        if not accounts:
            c = os.environ.get("NAVER_COOKIES", "").strip()
            if c:
                accounts.append((1, c))
    if priority:
        by_id = dict(accounts)
        ordered = [(int(i), by_id[int(i)]) for i in priority if int(i) in by_id]
        if ordered:
            return ordered
    return accounts


_COOKIE_KEYS = ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite")


def _parse_cookies(cookie_str) -> list:
    """쿠키 문자열("a=1; b=2") 또는 storage_state 쿠키 목록 → add_cookies용 목록."""
    if isinstance(cookie_str, list):
        out = []
        for c in cookie_str:
            if not isinstance(c, dict) or not c.get("name") or not c.get("domain"):
                continue
            item = {k: c[k] for k in _COOKIE_KEYS if k in c}
            item.setdefault("path", "/")
            if item.get("sameSite") not in ("Strict", "Lax", "None"):
                item.pop("sameSite", None)
            out.append(item)
        return out
    cookies = []
    for part in cookie_str.split(";"):
        part = part.strip()
        if "=" in part:
            name, _, value = part.partition("=")
            cookies.append({
                "name": name.strip(),
                "value": value.strip(),
                "domain": ".naver.com",
                "path": "/",
            })
    return cookies


def _has_login_token(cookie_str) -> bool:
    if isinstance(cookie_str, list):
        return any(isinstance(c, dict) and c.get("name") in ("NID_AUT", "NID_SES") for c in cookie_str)
    return any(k in cookie_str for k in ("NID_AUT", "NID_SES"))


def _is_login_page(page) -> bool:
    return "nid.naver.com" in page.url


def _with_start_date(url: str, datekey: str) -> str:
    """URL의 startDate/startDateTime 쿼리를 대상 날짜로 교체 (달력이 해당 날짜 기준으로 열리도록).

    예전에는 startDateTime을 지우기만 했는데, 네이버 예약 링크(booking.naver.com/booking/5/...)는
    달력의 기준 월을 startDateTime으로 잡는 경우가 많아 지워 버리면 "오늘" 기준 달이 열렸다.
    두 파라미터를 모두 대상 날짜로 맞춰 준다.
    """
    try:
        parts = urlparse(url)
        q = parse_qs(parts.query)
        q["startDate"] = [datekey]
        if "startDateTime" in q or "endDateTime" in q:
            q["startDateTime"] = [f"{datekey}T00:00:00+09:00"]
            q.pop("endDateTime", None)   # 대상 날짜보다 앞선 종료일이 남아 있으면 범위가 어긋난다
        return urlunparse(parts._replace(query=urlencode(q, doseq=True)))
    except Exception:
        return url


def _dump_dom_debug(page, tag: str) -> None:
    """셀렉터 디버깅용 DOM 요약을 로그로 출력하고 HTML을 스크린샷 폴더에 저장.

    page.content()가 1~3초씩 걸려 계정마다 반복하면 다음 계정 시도가 그만큼
    늦어진다. 진단에는 한 번이면 충분하므로 프로세스당 1회만 남긴다
    (AUTO_BOOK_DEBUG_DOM=1이면 매번).
    """
    global _dom_dumped
    if _dom_dumped and os.environ.get("AUTO_BOOK_DEBUG_DOM", "").strip() not in ("1", "true", "yes"):
        _log(f"DOM 디버그 생략 ({tag}) — 이번 실행에서 이미 남김")
        return
    _dom_dumped = True
    try:
        _log(f"--- DOM 디버그 ({tag}) ---")
        _log(f"URL: {page.url}")
        info = page.evaluate(
            """() => {
                const pick = (els, n) => Array.from(els).slice(0, n).map(e => ({
                    tag: e.tagName, cls: (e.className || '').toString().slice(0, 80),
                    txt: (e.innerText || '').trim().replace(/\\s+/g, '|').slice(0, 40),
                    dis: e.disabled || e.getAttribute('aria-disabled') || ''
                }));
                const notCal = Array.from(document.querySelectorAll('button, a[role=button], li'))
                    .filter(e => !(e.className || '').toString().includes('calendar'));
                return {
                    timeish: pick(document.querySelectorAll('[class*=time i], [class*=Time]'), 25),
                    calendarish: pick(document.querySelectorAll('[class*=calendar i]'), 8),
                    noncal_buttons: pick(notCal, 60),
                };
            }"""
        )
        for group, items in info.items():
            _log(f"[{group}]")
            for it in items:
                _log(f"  <{it['tag']}> cls={it['cls']!r} dis={it['dis']!r} txt={it['txt']!r}")
        SHOT_DIR.mkdir(exist_ok=True)
        (SHOT_DIR / f"{datetime.now(KST).strftime('%m%d_%H%M%S')}_{tag}.html").write_text(
            page.content(), encoding="utf-8")
    except Exception as exc:
        _log(f"DOM 디버그 실패: {exc}")


def _poll_until(page, check, cap_ms: int, step_ms: int = 200) -> bool:
    """조건이 참이 되면 즉시 True (고정 sleep 대신 사용). cap_ms까지만 기다린다."""
    deadline = time_mod.time() + cap_ms / 1000
    while True:
        try:
            if check():
                return True
        except Exception:
            pass
        if time_mod.time() >= deadline:
            return False
        page.wait_for_timeout(step_ms)


# 진행/확정 버튼 탐색 — 대기(_has_any_button)·클릭(_click_cta)·드라이런 보고가 모두 이것 하나를 쓴다.
#
# 예전에는 셋이 제각각이었다. 대기는 button·a를 JS로, 클릭은 Playwright의
# has-text로, 드라이런은 button:has-text만 봐서 "대기는 버튼이 있다는데 클릭은 못 찾고,
# 드라이런은 'None'이라 해 놓고 성공으로 보고"하는 일이 생겼다 (2026-10-06 실측).
# 또 문구 비교가 공백에 민감해서 "동의하고<br>예약하기"·"예약신청" 같은 표기를 놓쳤다.
#   - 공백을 모두 지우고 비교한다
#   - button·a 외에 role=button·submit input도 본다
#   - 보이지 않거나 비활성(자기 자신·바로 위 조상)인 것은 뺀다
#   - 같은 문구 후보가 여럿이면 라벨이 가장 짧은 것(=정확히 그 문구), 그다음 화면 아래쪽
#     (하단 고정 CTA)을 고른다
_JS_FIND_CTA = r"""([texts, badClass, badText, mark]) => {
    const norm = (s) => (s || '').replace(/\s+/g, '');
    const labelOf = (el) => norm(el.tagName === 'INPUT' ? el.value : (el.innerText || el.textContent));
    const off = (el) => {
        for (let e = el, i = 0; e && i < 3; e = e.parentElement, i++) {
            if (e.disabled || (e.getAttribute && e.getAttribute('aria-disabled') === 'true')) return true;
        }
        return false;
    };
    const els = Array.from(document.querySelectorAll(
        'button, a, [role="button"], input[type="submit"], input[type="button"]'));
    document.querySelectorAll('[data-ab-cta]').forEach(e => e.removeAttribute('data-ab-cta'));
    for (const want of texts.map(norm)) {
        const hits = [];
        for (const el of els) {
            const cls = (el.className || '').toString().toLowerCase();
            if (badClass.some(x => cls.includes(x))) continue;
            const t = labelOf(el);
            if (!t || t.length > 30 || !t.includes(want)) continue;
            if (badText.some(x => t.includes(norm(x)))) continue;
            if (off(el) || !el.getClientRects().length) continue;
            // 안쪽에 같은 문구의 버튼이 또 있으면 바깥 래퍼 말고 그쪽을 누른다
            if (el.querySelector('button, a, [role="button"]')
                && Array.from(el.querySelectorAll('button, a, [role="button"]')).some(c => labelOf(c).includes(want))) continue;
            hits.push({el, t, y: el.getBoundingClientRect().top});
        }
        if (!hits.length) continue;
        hits.sort((a, b) => a.t.length - b.t.length || b.y - a.y);
        if (mark) hits[0].el.setAttribute('data-ab-cta', '1');
        return {text: want, label: hits[0].t, tag: hits[0].el.tagName.toLowerCase()};
    }
    return null;
}"""

# 진단용: 화면에 보이는 클릭 가능한 요소 전부 (드라이런·실패 로그에 남겨 문구를 맞추는 데 쓴다)
_JS_LIST_CLICKABLES = r"""() => {
    const out = [];
    for (const el of document.querySelectorAll(
            'button, a, [role="button"], input[type="submit"], input[type="button"]')) {
        if (!el.getClientRects().length) continue;
        const t = ((el.tagName === 'INPUT' ? el.value : el.innerText) || '').replace(/\s+/g, ' ').trim();
        if (!t || t.length > 30) continue;
        const dis = el.disabled || el.getAttribute('aria-disabled') === 'true';
        out.push(`${el.tagName.toLowerCase()}${dis ? '(비활성)' : ''}:${t}`);
    }
    return out.slice(-25);
}"""


def _find_cta(page, texts: list, mark: bool = False) -> dict | None:
    """texts 우선순위대로 "진짜" CTA를 찾는다. mark=True면 그 요소에 data-ab-cta="1"을 단다."""
    try:
        return page.evaluate(
            _JS_FIND_CTA,
            [texts, [c.lower() for c in _CTA_EXCLUDE_CLASS], list(_CTA_EXCLUDE_TEXT), mark],
        ) or None
    except Exception:
        return None


def _log_clickables(page, tag: str) -> None:
    try:
        items = page.evaluate(_JS_LIST_CLICKABLES) or []
    except Exception:
        return
    _log(f"[{tag}] 화면의 버튼들: " + (" | ".join(items) if items else "(없음)"))


# 방금 누른 진행 버튼(data-ab-cta)이 사라졌는지 — 화면이 다음 단계로 넘어갔다는 신호.
# 확정 버튼 후보에 '다음'도 있어서, 화면이 그대로인데 같은 '다음' 버튼을 확정 버튼으로
# 착각하는 일이 있었다 (2026-10-06 드라이런: 시간 선택 화면 그대로인데 "확정 버튼: '다음'").
_JS_CTA_GONE = r"""() => {
    const el = document.querySelector('[data-ab-cta="1"]');
    return !el || !el.isConnected || !el.getClientRects().length;
}"""

# 페이지에 '로그인' 버튼이 보이면 로그인 안 된 상태일 가능성이 크다 (쿠키 만료)
_JS_LOGGED_OUT = r"""() => Array.from(document.querySelectorAll('button, a')).some(
    el => el.getClientRects().length && (el.innerText || '').replace(/\s+/g, '') === '로그인')"""


def _left_stage(page, before_url: str) -> bool:
    """진행 버튼을 누른 뒤 실제로 다음 화면으로 넘어갔는지 (URL 변경 또는 눌렀던 버튼 소멸)."""
    try:
        if before_url and page.url != before_url:
            return True
        return bool(page.evaluate(_JS_CTA_GONE))
    except Exception:
        return True   # 이동 중이라 평가가 끊겼다 = 넘어가는 중


def _looks_logged_out(page) -> bool:
    try:
        return bool(page.evaluate(_JS_LOGGED_OUT))
    except Exception:
        return False


def _has_any_button(page, texts: list) -> bool:
    """texts 중 하나가 들어간 "진짜" CTA가 화면에 있는지.

    탭("예약하기" 탭처럼 같은 글자를 쓰는 요소)·비활성·아직 숨겨진 버튼은 제외한다.
    이걸 빼면 탭 하나 때문에 항상 참이 돼서, 이 함수로 기다리는 의미가 없어진다
    (실제로 CTA가 나타나기 전에 클릭을 시도해 실패했다).
    """
    return _find_cta(page, texts) is not None


def _wait_next_after_time(page) -> None:
    """시간 선택 후 진행 버튼이 뜨면 즉시 다음 단계로 (고정 1.2초 대기 대체)."""
    page.wait_for_timeout(250)
    _poll_until(page, lambda: _has_any_button(page, _NEXT_BUTTON_TEXTS), 950, 150)


def _click_if_found(page, locator, timeout_ms: int = 2000) -> bool:
    try:
        locator.first.click(timeout=timeout_ms)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 날짜 선택
#
# 예전 구현은 "대상 월이 보이는가"를 헤더 문자열 부분일치로 판단하고, 아니면
# '다음 달'을 눌렀다. 그런데 (1) 날짜 클릭이 실패해도 다음 달로 넘어가고
# (2) "2월"이 "12월"에도 부분일치하며 (3) 헤더를 못 읽으면 무조건 클릭을 시도해서,
# 2026-07을 요청해도 다음 달 버튼을 7번 눌러 2027-02 달력을 보는 일이 생겼다.
# 그 상태로 시간 선택까지 그대로 진행됐으니 "엉뚱한 날짜 예약" 위험도 있었다.
#
# 지금은 달력을 브라우저 안에서 한 번에 훑어(_JS_SCAN_CALENDAR):
#   - 표시 중인 연/월을 실제로 파싱하고
#   - 날짜 칸이 어느 달에 속하는지 확인한 뒤 대상 날짜 칸만 찍고
#   - 대상 월이 이미 보이는데 그 날짜를 못 고르면 달 이동을 하지 않는다.
# 이동이 필요할 때만, 필요한 방향으로, 필요한 횟수만큼 움직인다.
# ---------------------------------------------------------------------------

_JS_SCAN_CALENDAR = r"""(target) => {
    const [ty, tm, td] = target.split('-').map(Number);
    const txt = (el) => (el.textContent || '').replace(/\s+/g, ' ').trim();

    // --- 달력 루트: 날짜 숫자 칸을 가장 많이 품은 요소 (같으면 바깥쪽) ---
    const roots = Array.from(document.querySelectorAll(
        '[class*="calendar" i],[id*="calendar" i],[data-testid*="calendar" i]'));
    const dayCount = (el) => Array.from(el.querySelectorAll('button,a,td,li,span,div'))
        .filter(e => /^\d{1,2}$/.test(txt(e))).length;
    let root = null, best = 0;
    for (const r of roots) {
        const n = dayCount(r);
        if (n > best) { best = n; root = r; }
    }
    if (!root || best < 10) return {calendar: false};

    // --- 월 헤더 파싱 ("2026.07", "2026. 7.", "2026년 7월", "7월") ---
    const parseYm = (s) => {
        let m = s.match(/(\d{4})\s*[.\-\/년]\s*(\d{1,2})\s*(?:월|[.\-\/]|$)/);
        if (m) return {y: +m[1], m: +m[2]};
        m = s.match(/(?:^|[^\d])(\d{1,2})\s*월(?!\s*[가-힣])/);
        if (m) return {y: null, m: +m[1]};
        return null;
    };
    const headers = [];
    for (const el of root.querySelectorAll('*')) {
        const s = txt(el);
        if (!s || s.length > 24) continue;
        const ym = parseYm(s);
        if (!ym || ym.m < 1 || ym.m > 12) continue;
        // 같은 표기를 가진 더 안쪽 요소가 있으면 그쪽을 헤더로 삼는다
        if (Array.from(el.children).some(c => parseYm(txt(c)))) continue;
        headers.push({el, y: ym.y, m: ym.m, label: s});
    }
    // 연도 없는 헤더("8월")는 앞선 헤더의 연도를 잇고, 그래도 없으면 오늘 기준 추정
    const now = new Date();
    let carry = null;
    for (const h of headers) { if (h.y) carry = h.y; else if (carry) h.y = carry; }
    for (const h of headers) {
        if (!h.y) h.y = h.m < now.getMonth() + 1 ? now.getFullYear() + 1 : now.getFullYear();
    }
    const monthOf = (el) => {
        let found = null;   // 문서 순서상 이 칸보다 앞에 있는 마지막 헤더
        for (const h of headers) {
            if (h.el.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) found = h;
        }
        return found;
    };

    // --- 날짜 칸의 날짜 읽기: 속성 우선, 없으면 숫자 텍스트 + 소속 월 ---
    const DATE_ATTRS = ['data-date', 'data-datekey', 'data-value', 'data-day',
                        'data-testid', 'aria-label', 'title'];
    const attrDate = (el) => {
        if (!el.getAttribute) return null;
        for (const a of DATE_ATTRS) {
            const v = el.getAttribute(a);
            if (!v) continue;
            let m = v.match(/(\d{4})[.\-\/](\d{1,2})[.\-\/](\d{1,2})/);
            if (m) return [+m[1], +m[2], +m[3]];
            m = v.match(/(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일/);
            if (m) return [+m[1], +m[2], +m[3]];
            m = v.match(/(\d{1,2})월\s*(\d{1,2})일/);
            if (m) return [null, +m[1], +m[2]];
        }
        return null;
    };
    const BAD = /disable|dimmed|soldout|sold_out|unselectable|blocked|closed|impossible|past|off\b/;
    const isDisabled = (el) => {
        let e = el;
        for (let i = 0; i < 4 && e; i++, e = e.parentElement) {
            if (e.disabled) return true;
            if (e.getAttribute && e.getAttribute('aria-disabled') === 'true') return true;
            if (BAD.test((e.className || '').toString().toLowerCase())) return true;
        }
        return false;
    };

    // 날짜 칸의 "일" 숫자. 칸 안에 배지/가격 같은 텍스트가 더 있어도(예: "1 예약가능")
    // 숫자만 든 말단 요소가 정확히 하나면 그것을 날짜로 본다.
    const isNum = (el) => /^\d{1,2}$/.test(txt(el));
    const dayNum = (el) => {
        const s = txt(el);
        if (/^\d{1,2}$/.test(s)) return +s;
        if (!s || s.length > 40) return null;
        const leaves = Array.from(el.querySelectorAll('*')).filter(
            e => isNum(e) && !Array.from(e.children).some(isNum));
        return leaves.length === 1 ? +txt(leaves[0]) : null;
    };

    let picked = null, sawDay = false, disabledDay = false;
    for (const el of root.querySelectorAll('button,a,td,li,[role="button"],[role="gridcell"]')) {
        let y = null, mo = null, d = null;
        const ad = attrDate(el);
        if (ad) { y = ad[0]; mo = ad[1]; d = ad[2]; }
        if (d === null) {
            d = dayNum(el);
            if (d === null) continue;
            const h = monthOf(el);
            if (!h) continue;          // 어느 달인지 모르는 칸은 절대 클릭하지 않는다
            y = h.y; mo = h.m;
        } else if (y === null) {
            const h = monthOf(el);
            y = h ? h.y : ty;
        }
        if (mo !== tm || d !== td || y !== ty) continue;
        if (!el.getClientRects().length) continue;
        sawDay = true;
        if (isDisabled(el)) { disabledDay = true; continue; }
        picked = el;
        break;
    }
    if (picked) {   // td/li를 잡았으면 실제 클릭 대상인 안쪽 버튼으로 내려간다
        const inner = picked.querySelector('button,a,[role="button"]');
        if (inner && inner.getClientRects().length) picked = inner;
        document.querySelectorAll('[data-ab-pick]').forEach(e => e.removeAttribute('data-ab-pick'));
        picked.setAttribute('data-ab-pick', '1');
    }
    return {
        calendar: true,
        found: !!picked,
        sawDay, disabledDay,
        months: headers.map(h => ({y: h.y, m: h.m})),
        header: headers.map(h => h.label).join(' / ') || txt(root).slice(0, 40),
    };
}"""

# 선택된 날짜 칸을 읽어 "지금 무슨 날짜가 선택돼 있는지" 확인 (엉뚱한 날짜 방지용).
# aria-current는 '오늘'을 표시하는 데도 쓰여 선택과 헷갈리므로 보지 않는다.
_JS_SELECTED_DATES = r"""() => {
    const out = [];
    for (const el of document.querySelectorAll('[aria-selected="true"],[aria-pressed="true"]')) {
        for (const a of ['data-date', 'data-datekey', 'data-value', 'aria-label', 'title']) {
            const v = el.getAttribute(a);
            if (!v) continue;
            const m = v.match(/(\d{4})[.\-\/](\d{1,2})[.\-\/](\d{1,2})/)
                   || v.match(/(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일/);
            if (m) { out.push([+m[1], +m[2], +m[3]]); break; }
        }
    }
    return out.slice(0, 5);
}"""


def _scan_calendar(page, datekey: str) -> dict:
    try:
        return page.evaluate(_JS_SCAN_CALENDAR, datekey) or {}
    except Exception as exc:
        _log(f"달력 파싱 실패: {exc}")
        return {}


def _selected_conflict(page, datekey: str) -> str | None:
    """달력에서 '선택됨'으로 표시된 날짜가 대상과 다르면 그 사유 문자열을 돌려준다."""
    target = datetime.strptime(datekey, "%Y-%m-%d")
    try:
        picked = page.evaluate(_JS_SELECTED_DATES) or []
    except Exception:
        return None
    full = [p for p in picked if p[0] and p[1]]
    if not full:
        return None
    if any(p[0] == target.year and p[1] == target.month and p[2] == target.day for p in full):
        return None
    shown = ", ".join(f"{p[0]}-{p[1]:02d}-{p[2]:02d}" for p in full[:3])
    return f"달력에 선택된 날짜가 다름 (선택됨: {shown})"


def _months_label(months: list) -> str:
    return ", ".join(f"{m['y']}년 {m['m']}월" for m in months[:4]) or "(월 표기 없음)"


def _move_month(page, forward: bool) -> bool:
    """달력을 다음/이전 달로 이동. 클릭에 성공하면 True."""
    if forward:
        sels = ('[class*="calendar" i] button[class*="next" i]', 'button[class*="next" i]',
                '[class*="calendar" i] [aria-label*="다음"]', '[aria-label*="다음 달"]',
                '[aria-label*="다음달"]')
    else:
        sels = ('[class*="calendar" i] button[class*="prev" i]', 'button[class*="prev" i]',
                '[class*="calendar" i] [aria-label*="이전"]', '[aria-label*="이전 달"]',
                '[aria-label*="이전달"]')
    for sel in sels:
        loc = page.locator(sel)
        try:
            if not loc.count():
                continue
        except Exception:
            continue
        if _click_if_found(page, loc, 1500):
            page.wait_for_timeout(400)
            return True
    return False


def _select_date(page, datekey: str) -> tuple[bool, str]:
    """달력에서 datekey(YYYY-MM-DD)를 선택한다.

    반환: (성공 여부, 사유). 실패 사유가 "no_calendar"면 달력이 없는 페이지라는 뜻이고,
    그 외에는 호출부가 그대로 실패 메시지로 쓸 수 있는 설명이다.
    대상 월로 갈 수 없거나 그 날짜를 고를 수 없으면 **다른 달을 헤매지 않고** 실패로 끝낸다.
    """
    target = datetime.strptime(datekey, "%Y-%m-%d")
    tkey = target.year * 12 + target.month

    state = _scan_calendar(page, datekey)
    if not state.get("calendar"):
        # 달력이 늦게 그려지는 경우가 있어 한 번 더 짧게 기다려 본다.
        # (예전에는 여기서 곧바로 "달력 없음"으로 판정해 빈 페이지에서 예약을 포기했다)
        if _poll_until(page, lambda: bool(_scan_calendar(page, datekey).get("calendar")), 2500, 300):
            state = _scan_calendar(page, datekey)
        else:
            return False, "no_calendar"

    # 이동 한도는 처음 본 달과의 실제 거리(+여유 2)로 잡는다. 예전처럼 무조건 7번씩
    # 넘기면 도달 못 할 달을 향해 헛돌며 시간만 쓴다 (그리고 엉뚱한 달에서 끝났다).
    budget = None
    moved = 0
    while True:
        months = state.get("months") or []
        header = state.get("header") or ""
        if state.get("found"):
            loc = page.locator('[data-ab-pick="1"]')
            if not _click_if_found(page, loc, 2500):
                return False, f"{datekey} 날짜 칸 클릭 실패 (표시 중: {header})"
            # 시간대 목록이 다시 그려질 시간만 주고, 준비되면 바로 진행
            page.wait_for_timeout(500)
            _wait_any(page, _TIME_UI_SELECTOR, 1200)
            conflict = _selected_conflict(page, datekey)
            if conflict:
                return False, conflict
            _log(f"날짜 선택 완료: {datekey} (달력 표시: {header})")
            return True, "ok"

        shown = [m["y"] * 12 + m["m"] for m in months if m.get("y") and m.get("m")]
        if tkey in shown:
            # 대상 월은 이미 보인다 → 달을 넘겨도 그 날짜가 나올 리 없다.
            # (예전 코드가 여기서 다음 달로 넘어가며 엉뚱한 달까지 밀려났다)
            why = "품절/비활성" if state.get("disabledDay") else "달력에 없음"
            return False, f"{datekey}를 선택할 수 없음 — {why} (표시 중: {header})"
        if not shown:
            return False, f"달력의 연/월 표기를 읽지 못해 날짜를 특정할 수 없음 (표시 중: {header})"

        # 필요한 방향으로만 한 달씩 이동 (가장 가까운 표시 월 기준)
        nearest = min(shown, key=lambda k: abs(k - tkey))
        forward = tkey > nearest
        if budget is None:
            budget = min(14, abs(tkey - nearest) + 2)
        if moved >= budget:
            return False, (f"달력 이동 {moved}회로도 {target.year}년 {target.month}월에 도달하지 못함 "
                           f"(표시 중: {_months_label(months)})")
        moved += 1
        if not _move_month(page, forward):
            return False, (f"달력을 {target.year}년 {target.month}월로 이동하지 못함 "
                           f"({'다음' if forward else '이전'} 달 버튼 없음, 표시 중: {_months_label(months)})")
        state = _scan_calendar(page, datekey)
        new_shown = [m["y"] * 12 + m["m"] for m in (state.get("months") or []) if m.get("y") and m.get("m")]
        if new_shown == shown:
            return False, (f"달력이 {target.year}년 {target.month}월로 넘어가지 않음 "
                           f"(표시 중: {_months_label(months)})")


def _page_date_conflict(page, datekey: str) -> str | None:
    """확정 화면에 적힌 예약 날짜가 대상과 다르면 사유를 돌려준다 (마지막 안전장치).

    연도까지 있는 날짜 표기를 모두 긁어, 그중 대상 날짜가 하나도 없을 때만 불일치로 본다.
    (취소 기한·약관 개정일 같은 다른 날짜와의 공존은 허용하고, 연도 없이 "8월 1일"로만
    적힌 화면도 통과시킨다 — 확실한 불일치가 아니면 예약을 막지 않는다.)
    """
    target = datetime.strptime(datekey, "%Y-%m-%d")
    try:
        found = page.evaluate(
            r"""() => {
                const t = document.body ? document.body.innerText || '' : '';
                const full = [], md = [];
                let m;
                const reFull = /(\d{4})\s*[.\-년]\s*(\d{1,2})\s*[.\-월]\s*(\d{1,2})/g;
                while ((m = reFull.exec(t)) !== null) full.push([+m[1], +m[2], +m[3]]);
                const reMd = /(\d{1,2})\s*월\s*(\d{1,2})\s*일/g;
                while ((m = reMd.exec(t)) !== null) md.push([+m[1], +m[2]]);
                return {full: full.slice(0, 40), md: md.slice(0, 40)};
            }"""
        ) or {}
    except Exception:
        return None
    full = found.get("full") or []
    if not full:
        return None
    if any(d[0] == target.year and d[1] == target.month and d[2] == target.day for d in full):
        return None
    # 연도 없이 "8월 1일"로만 적혀 있어도 대상 날짜가 화면에 있는 것으로 본다
    if any(d[0] == target.month and d[1] == target.day for d in (found.get("md") or [])):
        return None
    shown = ", ".join(f"{d[0]}-{d[1]:02d}-{d[2]:02d}" for d in full[:3])
    return f"확정 화면의 날짜가 요청과 다름 (화면: {shown} / 요청: {datekey})"


def _time_patterns(t: str, bare_12h: bool = True) -> list:
    """"19:30" → 페이지에 표기될 수 있는 형태들의 정규식 목록 (24시간/12시간/오전·오후).

    bare_12h=False면 오전/오후가 안 붙은 12시간 표기("7:30")는 후보에서 뺀다.
    페이지가 오전/오후를 구분해 표시하는데도 이 패턴을 쓰면, 예를 들어 22:00을
    요청했을 때 "오전 10:00" 버튼을 눌러 엉뚱한 시간을 예약할 수 있다.
    """
    h, m = t.split(":")
    h = int(h)
    pats = [rf"(?<!\d){h:02d}:{m}(?!\d)"]
    if h == 0:
        pats.append(rf"오전\s*12:{m}(?!\d)")
    elif h < 12:
        pats.append(rf"오전\s*{h}:{m}(?!\d)")
        if bare_12h:
            pats.append(rf"(?<!\d){h}:{m}(?!\d)")  # 앞자리 0 없는 표기 (예: "9:00")
    elif h == 12:
        pats.append(rf"오후\s*12:{m}(?!\d)")
    else:
        pats.append(rf"오후\s*{h - 12}:{m}(?!\d)")
        if bare_12h:
            pats.append(rf"(?<!\d){h - 12}:{m}(?!\d)")  # 12시간제 단독 표기 (예: "7:30")
    return [re.compile(p) for p in pats]


def _page_has_ampm(page) -> bool:
    """페이지가 오전/오후를 구분해 표기하는지 (모호한 12시간 매칭 허용 여부 판단용)."""
    try:
        return bool(page.evaluate(
            "() => { const t = document.body ? document.body.textContent || '' : '';"
            "        return t.includes('오전') || t.includes('오후'); }"))
    except Exception:
        return True   # 판단 불가하면 안전한 쪽(모호한 매칭 금지)으로


def _find_time_button(page, t: str):
    """페이지의 모든 클릭 가능한 버튼에서 시간대 버튼을 찾는다.
    12시간/24시간 표기를 동일하게 취급: "15:00" 요청 시 "15:00", "오후 3:00", "3:00"
    (섹션 제목이 오후이거나 오전/오후 정보가 없는 경우) 모두 매칭.
    오전/오후 판정 우선순위: 버튼 자체 텍스트 → 부모 li 텍스트 → 앞쪽 섹션 제목."""
    try:
        idx = page.evaluate(
            """(target) => {
                const [thS, tmS] = target.split(':');
                const targetH = parseInt(thS), targetM = tmS;
                const bad = /unselectable|disable|dimmed|soldout|calendar/;
                // 오전/오후 섹션 제목 후보 (텍스트가 정확히 '오전'/'오후'인 말단 요소)
                const markers = Array.from(document.querySelectorAll('div,span,strong,em,dt,h3,h4'))
                    .filter(e => { const s = (e.textContent || '').trim(); return s === '오전' || s === '오후'; });
                function ampmFor(el) {
                    const own = (el.textContent || '');
                    if (own.includes('오후')) return '오후';
                    if (own.includes('오전')) return '오전';
                    const li = el.closest('li');
                    if (li) {
                        const lt = (li.textContent || '');
                        if (lt.includes('오후')) return '오후';
                        if (lt.includes('오전')) return '오전';
                    }
                    let best = '';
                    for (const m of markers) {
                        if (m.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)
                            best = (m.textContent || '').trim();
                    }
                    return best;
                }
                const all = Array.from(document.querySelectorAll('button, a'));
                for (let i = 0; i < all.length; i++) {
                    const b = all[i];
                    const cls = (b.className || '').toString();
                    if (b.disabled || bad.test(cls)) continue;
                    if (b.getAttribute('aria-disabled') === 'true') continue;
                    const mm = (b.textContent || '').trim().match(/(\\d{1,2})\\s*:\\s*(\\d{2})/);
                    if (!mm || mm[2] !== targetM) continue;
                    const h = parseInt(mm[1]);
                    const ap = ampmFor(b);
                    let ok;
                    if (ap === '오후') {
                        ok = (h >= 13 ? h : (h % 12) + 12) === targetH;   // "오후 3:00"도 "오후 15:00"도 15시
                    } else if (ap === '오전') {
                        ok = (h === 12 ? 0 : h) === targetH;
                    } else {
                        // 오전/오후 정보 없음: 24시간제 그대로 or 12시간제로 간주해 둘 다 허용
                        ok = h === targetH || (h <= 12 && h + 12 === targetH);
                    }
                    if (ok) return i;
                }
                return -1;
            }""",
            t,
        )
    except Exception:
        return None
    if idx is None or idx < 0:
        return None
    return page.locator("button, a").nth(idx)


# 시간대 칸이 "선택 불가"인지 — 자기 자신뿐 아니라 안쪽 버튼까지 본다.
# 네이버는 <li class="time_item"><button class="btn_time unselectable">오전 11:00</button></li>
# 처럼 li에는 아무 표시가 없어서, li만 보고 클릭하면 죽은 칸을 눌러 놓고 성공으로 착각한다.
_JS_TIME_BLOCKED = r"""(sel) => {
    const el = document.querySelector(sel);
    if (!el) return true;
    const BAD = /unselectable|disable|dimmed|soldout|sold_out|impossible|blocked|closed/;
    const bad = (e) => e && ((e.className || '').toString().toLowerCase().match(BAD)
                             || e.disabled || e.getAttribute('aria-disabled') === 'true');
    if (bad(el)) return true;
    for (const inner of el.querySelectorAll('button,a,[role="button"]')) {
        if (bad(inner)) return true;
    }
    return false;
}"""

# 클릭한 시간대가 실제로 "선택됨"으로 바뀌었는지
_JS_TIME_SELECTED = r"""() => {
    const SEL = /select|active|\bon\b|checked|current|chosen/;
    for (const el of document.querySelectorAll(
            '[class*="time" i] button,[class*="time" i] a,[class*="time" i] li')) {
        if (!/\d{1,2}\s*:\s*\d{2}/.test((el.textContent || ''))) continue;
        if (el.getAttribute('aria-selected') === 'true' || el.getAttribute('aria-pressed') === 'true') return true;
        if (SEL.test((el.className || '').toString().toLowerCase())) return true;
    }
    return false;
}"""


def _time_click_took(page) -> bool:
    """시간대 클릭이 실제로 먹혔는지 — 선택 표시가 생겼거나 진행 버튼이 활성화됐으면 True.

    둘 다 아니면 그 칸은 사실상 죽은 칸이다. 예전에는 이 확인이 없어서 선택 불가
    슬롯을 누르고도 "시간대 선택 완료"라고 보고했고, 다음 단계에서 "예약 진행 버튼을
    찾지 못함"이라는 엉뚱한 사유로 실패해 계정만 3개씩 소모했다.
    """
    def ok() -> bool:
        try:
            if page.evaluate(_JS_TIME_SELECTED):
                return True
        except Exception:
            pass
        return _has_any_button(page, _NEXT_BUTTON_TEXTS)

    return _poll_until(page, ok, 1500, 150)


def _select_time(page, wanted_times: list) -> str | None:
    """wanted_times(["15:00", ...]) 중 클릭 가능한 첫 시간대 선택. 성공 시 시간 문자열 반환.

    클릭 후 선택이 실제로 반영됐는지까지 확인한다 (반영 안 되면 선택 실패로 본다).
    """
    # 1차: 12시간/24시간 표기 통합 정밀 매칭
    for t in wanted_times:
        el = _find_time_button(page, t)
        if el is not None:
            try:
                el.scroll_into_view_if_needed(timeout=1500)
                el.click(timeout=2000)
                _wait_next_after_time(page)
                if _time_click_took(page):
                    return t
                _log(f"{t} 클릭했지만 선택이 반영되지 않음 — 다른 후보를 계속 찾는다")
            except Exception:
                pass
    # 2차: 텍스트 패턴 기반 탐색 (1차 정밀 매칭이 구조 변경 등으로 실패했을 때)
    bare_12h = not _page_has_ampm(page)
    for t in wanted_times:
        for pat in _time_patterns(t, bare_12h):
            # 1) 시간 텍스트가 들어간 버튼 직접 클릭
            # 2) 시간 텍스트가 들어간 li 내부의 버튼/a 클릭
            # 3) li 자체 클릭
            candidates = [
                page.locator("button").filter(has_text=pat),
                page.locator("li").filter(has_text=pat).locator("button, a"),
                page.locator("li").filter(has_text=pat),
                page.locator("a, span[role=button], label").filter(has_text=pat),
            ]
            for loc in candidates:
                try:
                    n = loc.count()
                except Exception:
                    continue
                for i in range(min(n, 6)):
                    el = loc.nth(i)
                    try:
                        cls = (el.get_attribute("class") or "")
                        if any(k in cls for k in ("disable", "soldout", "dimmed", "unselectable", "calendar")):
                            continue
                        try:
                            if el.is_disabled():
                                continue
                        except Exception:
                            pass
                        # li처럼 겉은 멀쩡한데 안쪽 버튼이 선택 불가인 칸을 걸러 낸다
                        el.evaluate("e => e.setAttribute('data-ab-time', '1')")
                        blocked = page.evaluate(_JS_TIME_BLOCKED, '[data-ab-time="1"]')
                        el.evaluate("e => e.removeAttribute('data-ab-time')")
                        if blocked:
                            continue
                        el.scroll_into_view_if_needed(timeout=1500)
                        el.click(timeout=2000)
                        _wait_next_after_time(page)
                        if _time_click_took(page):
                            return t
                    except Exception:
                        continue
    return None


_JS_TIME_SLOTS = r"""() => {
    const BAD = /unselectable|disable|dimmed|soldout|sold_out|impossible|blocked|closed/;
    const out = [];
    for (const el of document.querySelectorAll('button,a,[role="button"]')) {
        const t = (el.textContent || '').replace(/\s+/g, ' ').trim();
        const m = t.match(/(\d{1,2})\s*:\s*(\d{2})/);
        if (!m || !el.getClientRects().length) continue;
        const cls = (el.className || '').toString().toLowerCase();
        out.push({
            text: t.slice(0, 24),
            h: +m[1], mm: m[2],
            ampm: t.includes('오후') ? 'pm' : (t.includes('오전') ? 'am' : ''),
            blocked: !!(BAD.test(cls) || el.disabled || el.getAttribute('aria-disabled') === 'true'),
        });
    }
    return out.slice(0, 40);
}"""


def _blocked_slots(page, wanted_times: list) -> list:
    """요청한 시간대가 페이지에 "선택 불가" 상태로 떠 있으면 그 목록을 돌려준다.

    "칸 자체가 없다"(=슬롯 소멸)와 "칸은 있는데 못 누른다"(=매진·마감)를 구분하기 위한 것.
    후자는 계정을 바꿔도 결과가 같으므로 즉시 중단하고, 모니터도 잠시 쉬어야 한다.
    """
    try:
        slots = page.evaluate(_JS_TIME_SLOTS) or []
    except Exception:
        return []
    if slots:
        _log("페이지 시간대 상태: "
             + ", ".join(f"{s['text']}{'(선택불가)' if s['blocked'] else ''}" for s in slots[:8]))
    hit = []
    for t in wanted_times:
        th, tm = t.split(":")
        th = int(th)
        for s in slots:
            if s["mm"] != tm:
                continue
            h = s["h"]
            if s["ampm"] == "pm":
                h = h if h >= 13 else (h % 12) + 12
            elif s["ampm"] == "am":
                h = 0 if h == 12 else h
            if (h == th or (not s["ampm"] and h <= 12 and h + 12 == th)) and s["blocked"]:
                hit.append(t)
                break
    return hit


# 페이지 어디에 있든 수량 조절기(첫 번째)의 현재 값과 + 버튼. 티켓형 달력 등 비표준 화면은
# .section_option이 없거나 구조가 달라서, 클래스 이름(대소문자 무시)으로 찾는다.
# 네이버 CSS 모듈은 'Count__btn_plus__xxx'처럼 대문자라 예전 셀렉터 [class*=count]가 못 찾았다.
_JS_ANY_COUNT = r"""(mark) => {
    const cls = el => ((el && el.className && el.className.toString()) || '');
    const isNum = el => /(^|\s)count__num/i.test(cls(el)) || /(^|\s)(quantity|stepper)[_-]*(num|value)/i.test(cls(el));
    const isPlus = b => /btn_plus|(^|[\s_-])plus|increase|stepper[_-]*up/i.test(cls(b))
        || /증가|추가|더하기|늘리기|plus/i.test(b.getAttribute('aria-label') || '')
        || (b.textContent || '').trim() === '+';
    const visible = el => !!el && el.getClientRects().length > 0;
    const nums = Array.from(document.querySelectorAll('span, em, strong, div, input')).filter(e => isNum(e) && visible(e));
    for (const num of nums) {
        let box = num.parentElement, plus = null;
        for (let i = 0; box && i < 4 && !plus; i++, box = box.parentElement)
            plus = Array.from(box.querySelectorAll('button')).find(isPlus) || null;
        if (!plus) continue;
        document.querySelectorAll('[data-ab-plus]').forEach(e => e.removeAttribute('data-ab-plus'));
        if (mark) plus.setAttribute('data-ab-plus', '1');
        const raw = num.tagName === 'INPUT' ? num.value : num.textContent;
        return {
            value: parseInt((raw || '').replace(/[^\d]/g, ''), 10) || 0,
            plusOff: plus.disabled || plus.getAttribute('aria-disabled') === 'true' || /disabled/i.test(cls(plus)),
        };
    }
    return null;
}"""


def _ensure_quantity(page, count: int) -> str | None:
    """인원/수량 조절기가 있으면 count가 되도록 + 버튼을 누른다.

    반환: 로그용 설명 (조절기를 못 찾으면 None). 표준 화면 방식(.section_option)을 먼저
    시도하고, 없으면 페이지 전체에서 수량 조절기를 찾는다.
    """
    try:
        if page.evaluate(_JS_STD_COUNT):
            return _std_set_count(page, count)
        st = page.evaluate(_JS_ANY_COUNT, True)
        if not st:
            return None
        value = st.get("value") or 0
        while value < count:
            if st.get("plusOff"):
                return f"수량 {value}매 (요청 {count}매, 더 늘릴 수 없음)"
            before = value
            page.locator("[data-ab-plus]").first.click(timeout=2000)
            _poll_until(page, lambda: ((page.evaluate(_JS_ANY_COUNT, False) or {}).get("value") or 0) != before,
                        1500, 80)
            st = page.evaluate(_JS_ANY_COUNT, True) or {}
            value = st.get("value") or 0
            if value == before:
                return f"수량 {value}매 (+ 클릭이 반영되지 않음, 요청 {count}매)"
        return f"수량 {value}매"
    except Exception as e:
        return f"수량 설정 중 오류: {e}"


def _check_agreements(page) -> None:
    """약관 동의 체크박스 처리: '모두 동의'가 있으면 그것만, 없으면 미체크 박스 전부.

    확정 루프에서 반복 호출되므로, 없는 셀렉터를 기다리며 시간을 버리지 않도록
    count()로 존재를 먼저 확인하고 타임아웃도 짧게 잡는다 (예전에는 '모두 동의'가
    없는 페이지에서 매번 4×1.5초를 그냥 버렸다).
    """
    for sel in ('label:has-text("모두 동의")', 'label:has-text("전체 동의")',
                ':text("모두 동의")', ':text("전체 동의")'):
        loc = page.locator(sel)
        try:
            if not loc.count():
                continue
        except Exception:
            continue
        if _click_if_found(page, loc, 800):
            page.wait_for_timeout(300)
            return
    try:
        boxes = page.locator('input[type=checkbox]')
        if not boxes.count():
            return
        for i in range(min(boxes.count(), 10)):
            box = boxes.nth(i)
            try:
                if not box.is_checked():
                    # 네이버 UI는 input이 숨겨진 경우가 많아 label 클릭이 안전
                    box_id = box.get_attribute("id")
                    if box_id and _click_if_found(page, page.locator(f'label[for="{box_id}"]'), 1000):
                        pass
                    else:
                        box.check(timeout=1000, force=True)
                    page.wait_for_timeout(200)
            except Exception:
                continue
    except Exception:
        pass


def _click_cta(page, texts: list) -> str | None:
    """하단 진행 버튼 클릭. 탭/알림받기 등 가짜 버튼은 건너뛰고 진짜 CTA만 클릭.

    클릭이 곧바로 페이지 이동을 일으키면 뒤따르는 조작에서 예외가 날 수 있는데,
    그때 "버튼을 못 찾았다"고 보고하면 실제로는 진행됐는데도 예약이 중단된다.
    URL이 바뀌었으면 클릭에 성공한 것으로 본다.
    """
    try:
        before_url = page.url
    except Exception:
        before_url = ""
    hit = _find_cta(page, texts, mark=True)
    if hit:
        el = page.locator('[data-ab-cta="1"]').first
        try:
            el.scroll_into_view_if_needed(timeout=1500)
            el.click(timeout=2500)
            return hit["label"]
        except Exception:
            try:
                if before_url and page.url != before_url:
                    return hit["label"]     # 클릭 직후 이동 — 성공으로 처리
            except Exception:
                pass
    try:
        if before_url and page.url != before_url:
            return "(페이지 이동 감지)"
    except Exception:
        pass
    return None


def _success_evidence(page) -> tuple[str, str] | None:
    """완료 페이지 도달 근거 (사람이 읽을 근거 문구, 예약번호). 완료가 아니면 None.

    확정 루프에서 반복 호출되므로 최대한 싸게 판정한다. page.inner_text("body")는
    문서 전체에 레이아웃 계산을 강제해 페이지가 클수록 느리므로, 판정에 충분한
    textContent를 브라우저 안에서 한 번에 매칭하고 결과만 받아온다.

    근거를 문자열로 돌려주는 건 진단용이다. "왜 완료라고 봤는지"가 로그·기록에
    남아야 이번 같은 오판을 사후에 짚을 수 있다.
    """
    try:
        path = urlparse(page.url).path.lower()
    except Exception:
        return None
    try:
        hit = page.evaluate(_SUCCESS_JS, _SUCCESS_TEXT) or {}
    except Exception:
        hit = {}
    text, no = hit.get("text") or "", hit.get("no") or ""
    if text:
        return f"완료 문구 '{text}'", no
    if no:
        return f"예약번호 {no}", no
    if _SUCCESS_PATH_RE.search(path):
        return f"완료 URL {path}", ""
    return None


# ---------------------------------------------------------------------------
# 네이버 예약 표준 화면 전용 경로 (m.booking.naver.com)
#
# 위의 범용 탐색은 화면 구조를 모를 때를 위한 것이라 추측이 많다. 2026-10-07 드라이런에서
# 확정 화면이 아직 로딩 중일 때 '동의하고 예약하기'에 잠깐 붙는 disabled 클래스 때문에
# 진짜 버튼을 빼고 헤더 제목 링크(h1>a '예약하기')를 확정 버튼으로 집었다.
# 표준 화면은 구조가 정해져 있으므로 정확한 셀렉터로 단계마다 확인하며 진행한다:
#   달력   .calendar_area>.calendar_month, 년월은 .calendar_title ("2026.10"),
#          날짜는 tbody.calendar_body>tr.calendar_week>td 의 span.num → 부모 button.calendar_date
#   시간   .time_area .time_list>.time_item ("오후 4:00" = "16:00" = "16시" = "16")
#   수량   .section_option (없을 수도 있음) — Count__btn_plus*, Count__disabled*, span.Count__num*
#   다음   button.NextButton__btn_next* (NextButton__disabled* 면 아직 비활성)
#   확정   h1>a '예약하기' 화면의 .section_booking_footer>.booking_inner>button.btn_request
#   완료   URL에 popup=bookingCompletion, 일시는 BookingCompletionModalLegacy__date*
# 네이버 클래스 뒤에 붙는 해시(__lyIDX 등)는 배포마다 바뀔 수 있어 "~로 시작"으로 찾는다.
# 버튼은 항상 문서 로딩이 끝나고(readyState complete) 해당 요소가 다 그려진 뒤에 찾는다.
# ---------------------------------------------------------------------------

def _cls_starts(prefix: str, tag: str = "") -> str:
    """CSS 모듈 클래스(Count__num__lyIDX 등)를 접두어로 찾는 셀렉터."""
    return f'{tag}[class^="{prefix}"], {tag}[class*=" {prefix}"]'


_STD_MONTH = ".calendar_area > .calendar_month"
_STD_TIME_ITEM = ".time_area .time_list > .time_item"
_STD_NEXT = _cls_starts("NextButton__btn_next", "button")
_STD_REQUEST = ".section_booking_footer > .booking_inner > button.btn_request"
_STD_DONE_DATE = _cls_starts("BookingCompletionModalLegacy__date")
_STD_DONE_PARAM = "popup=bookingCompletion"


_STD_DAY = f"{_STD_MONTH} tbody.calendar_body > tr.calendar_week button.calendar_date span.num"


def _std_page(page, wait_ms: int = 6000) -> bool:
    """표준 예약 화면(달력 구조)인지. 날짜 칸 구조(tr.calendar_week … span.num)까지 맞아야 한다.

    달력 껍데기는 먼저 오고 날짜 칸은 나중에 그려지므로, 달력 영역이 있으면 잠깐 기다린다.
    아니라고 판정하면 범용 탐색으로 가므로 왜 아닌지 구조를 로그로 남긴다.
    """
    try:
        if page.locator(".calendar_area").count() == 0:
            return False
        try:
            page.wait_for_selector(_STD_DAY, timeout=wait_ms, state="attached")
            return True
        except Exception:
            pass
        chain = page.evaluate(r"""() => {
            const b = document.querySelector('.calendar_area [class*="calendar_date"], .calendar_area td');
            const out = [];
            for (let e = b; e && out.length < 8; e = e.parentElement)
                out.push(e.tagName.toLowerCase() + (e.className ? '.' + e.className.toString().trim().split(/\s+/).join('.') : ''));
            return out.reverse().join(' > ') + (b ? ' | ' + b.innerHTML.slice(0, 120) : ' (날짜 칸 없음)');
        }""")
        _log(f"표준 달력 구조가 아님 — 범용 탐색으로 진행 ({chain})")
        return False
    except Exception:
        return False


def _wait_loaded(page, cap_ms: int = 8000) -> None:
    """HTML·스크립트 로딩이 끝날 때까지 (버튼 탐색의 기본 전제). 네트워크 유휴는 짧게만 본다."""
    try:
        page.wait_for_load_state("load", timeout=cap_ms)
    except Exception:
        pass
    try:
        page.wait_for_load_state("networkidle", timeout=2500)
    except Exception:
        pass


# 달력에서 대상 날짜 칸을 찾는다. 달력 표에는 앞뒤 달 날짜(27~30, 1~)도 섞여 있으므로
# 첫 '1'부터 숫자가 다시 작아지기 직전까지만 이번 달 칸으로 본다.
_JS_STD_DATE = r"""(target) => {
    const [ty, tm, td] = target.split('-').map(Number);
    const out = {months: [], found: false, disabled: false, sawDay: false};
    for (const mon of document.querySelectorAll('.calendar_area > .calendar_month')) {
        const title = mon.querySelector('.calendar_title');
        const m = ((title && title.textContent) || '').match(/(\d{4})\s*\.\s*(\d{1,2})/);
        if (!m) continue;
        const y = +m[1], mo = +m[2];
        out.months.push({y, m: mo});
        if (y !== ty || mo !== tm) continue;
        let started = false, prev = 0;
        const cells = mon.querySelectorAll(
            '.calendar_table > tbody.calendar_body > tr.calendar_week > td');
        for (const cell of cells) {
            const num = cell.querySelector('span.num');
            if (!num) continue;
            const d = parseInt(num.textContent.trim(), 10);
            if (!started) { if (d !== 1) continue; started = true; }
            else if (d < prev) break;          // 다음 달 칸 시작
            prev = d;
            if (d !== td) continue;
            const btn = num.closest('button.calendar_date');
            if (!btn) continue;
            out.sawDay = true;
            if (btn.disabled || btn.getAttribute('aria-disabled') === 'true'
                || /unselectable|disabled|soldout/.test(btn.className)) { out.disabled = true; break; }
            document.querySelectorAll('[data-ab-pick]').forEach(e => e.removeAttribute('data-ab-pick'));
            btn.setAttribute('data-ab-pick', '1');
            out.found = true;
            break;
        }
    }
    return out;
}"""


# 현재 시간대 목록에 표시를 달고 그 내용을 돌려준다 (목록이 없으면 '')
_JS_STD_TIME_MARK = r"""() => {
    const ul = document.querySelector('.time_area .time_list');
    if (!ul) return '';
    ul.setAttribute('data-ab-old', '1');
    return (ul.textContent || '').replace(/\s+/g, ' ').trim();
}"""

_JS_STD_TIME_STATE = r"""() => {
    const ul = document.querySelector('.time_area .time_list');
    if (!ul) return {items: 0, old: false, text: ''};
    return {items: ul.querySelectorAll(':scope > .time_item').length,
            old: ul.hasAttribute('data-ab-old'),
            text: (ul.textContent || '').replace(/\s+/g, ' ').trim()};
}"""


def _std_wait_times(page, before: str, cap_ms: int = 8000) -> None:
    """날짜 선택 뒤 시간대 목록이 새로 그려지고 더 바뀌지 않을 때까지 기다린다."""
    def fresh() -> bool:
        st = page.evaluate(_JS_STD_TIME_STATE) or {}
        return st.get("items", 0) > 0 and (not st.get("old") or st.get("text") != before)

    if not _poll_until(page, fresh, cap_ms, 100):
        # 같은 노드를 재사용하면서 내용도 같은 경우(같은 회차 구성)일 수 있다 — 아래 안정화 확인으로 넘어간다
        _log("시간대 목록이 바뀌는 것을 확인하지 못함 — 현재 목록으로 진행")
    _wait_loaded(page, 3000)
    last = None
    for _ in range(10):     # 두 번 연속 같은 내용이면 다 그려진 것으로 본다
        st = page.evaluate(_JS_STD_TIME_STATE) or {}
        cur = (st.get("items"), st.get("text"))
        if cur == last and cur[0]:
            return
        last = cur
        page.wait_for_timeout(200)


def _std_select_date(page, datekey: str) -> tuple[bool, str]:
    target = datetime.strptime(datekey, "%Y-%m-%d")
    tkey = target.year * 12 + target.month
    for _ in range(14):
        try:
            page.wait_for_selector(f"{_STD_MONTH} button.calendar_date span.num", timeout=8000)
        except Exception:
            return False, "달력 날짜 칸이 그려지지 않음"
        st = page.evaluate(_JS_STD_DATE, datekey) or {}
        months = st.get("months") or []
        label = ", ".join(f"{m['y']}.{m['m']:02d}" for m in months) or "(년월 표기 없음)"
        if st.get("found"):
            # 날짜를 누르면 .time_area가 새로 생기거나 다시 그려진다. 이전 날짜의 목록이 남아 있는
            # 동안 시간대를 읽으면 안 되므로, 지금 목록에 표시를 달아 두고 바뀌는지 본다.
            before = page.evaluate(_JS_STD_TIME_MARK)
            page.locator('[data-ab-pick="1"]').first.click(timeout=2500)
            # 선택이 반영됐는지 (aria-selected) 확인 — 엉뚱한 날짜로 시간대를 고르면 안 된다
            ok = _poll_until(page, lambda: page.evaluate(
                "() => { const b = document.querySelector('[data-ab-pick=\"1\"]');"
                "        return !!b && (b.getAttribute('aria-selected') === 'true'"
                "               || /selected/.test(b.className)); }"), 3000, 100)
            if not ok:
                return False, f"{datekey} 날짜를 눌렀지만 선택 표시가 생기지 않음 (달력: {label})"
            _std_wait_times(page, before)
            _log(f"날짜 선택 완료: {datekey} (달력: {label})")
            return True, "ok"
        shown = [m["y"] * 12 + m["m"] for m in months]
        if not shown:
            return False, "달력 년월(.calendar_title)을 읽지 못함"
        if tkey in shown:
            why = "선택 불가(마감·휴무)" if st.get("disabled") else "달력에 없음"
            return False, f"{datekey}를 선택할 수 없음 — {why} (달력: {label})"
        forward = tkey > max(shown)
        btn = page.locator(f"{_STD_MONTH} .calendar_title button.{'btn_next' if forward else 'btn_prev'}").first
        try:
            if btn.is_disabled():
                return False, f"달력을 {target.year}.{target.month:02d}로 넘길 수 없음 (달력: {label})"
            btn.click(timeout=2000)
        except Exception:
            return False, f"{'다음' if forward else '이전'}달 버튼을 누르지 못함 (달력: {label})"
        _poll_until(page, lambda: (page.evaluate(_JS_STD_DATE, datekey) or {}).get("months") != months,
                    3000, 100)
    return False, f"달력을 {target.year}.{target.month:02d}까지 넘기지 못함"


# 시간대 목록 읽기. 버튼 안의 재고 표시(span.stock)는 빼고 시간 글자만 본다.
# "오후 4:00" / "16:00" / "16시" / "16시 30분" / "16" 을 모두 (시, 분, 오전·오후 표기 여부)로 바꾼다.
_JS_STD_TIMES = r"""() => {
    const out = [];
    document.querySelectorAll('[data-ab-time]').forEach(e => e.removeAttribute('data-ab-time'));
    document.querySelectorAll('.time_area .time_list > .time_item').forEach((li, i) => {
        const btn = li.querySelector('button') || li;
        const clone = btn.cloneNode(true);
        clone.querySelectorAll('.stock').forEach(s => s.remove());
        const t = (clone.textContent || '').replace(/\s+/g, ' ').trim();
        let h = null, mm = 0, m;
        if ((m = t.match(/(\d{1,2})\s*:\s*(\d{2})/))) { h = +m[1]; mm = +m[2]; }
        else if ((m = t.match(/(\d{1,2})\s*시(?:\s*(\d{1,2})\s*분)?/))) { h = +m[1]; mm = m[2] ? +m[2] : 0; }
        else if ((m = t.match(/^(?:오전|오후)?\s*(\d{1,2})$/))) { h = +m[1]; }
        const pm = t.includes('오후'), am = t.includes('오전');
        if (h !== null) {
            if (pm && h < 12) h += 12;
            if (am && h === 12) h = 0;
        }
        const off = btn.disabled || btn.getAttribute('aria-disabled') === 'true'
                    || /unselectable|disabled|soldout|sold_out/.test((btn.className || '') + ' ' + (li.className || ''));
        btn.setAttribute('data-ab-time', String(i));
        out.push({i, text: t, h, mm, ampm: pm || am, off});
    });
    return out;
}"""


_JS_STD_TIME_PICKED = r"""(i) => {
    const li = document.querySelectorAll('.time_area .time_list > .time_item')[i];
    if (!li) return false;
    const b = li.querySelector('button') || li;
    return b.getAttribute('aria-selected') === 'true' || /selected|active/.test(b.className + ' ' + li.className);
}"""


# 시간대 없이 하루 단위로 파는 상품의 "시간" 이름 (check_booking.DAY_UNIT_TIME과 같은 값).
# 워커가 이 값 하나만 넘기면 시간 선택 단계를 건너뛴다.
DAY_UNIT = "종일"


def _std_pick_day_unit(page) -> tuple[str | None, list]:
    """하루 단위 상품: 시간 목록이 없으면 그대로 진행, 있으면 처음으로 고를 수 있는 것을 누른다.

    (선택 결과, 페이지 시간대 목록). 시간 목록이 있는데 전부 막혀 있으면 (None, 목록).
    """
    _poll_until(page, lambda: page.locator(_STD_TIME_ITEM).count() > 0, 1500, 100)
    slots = page.evaluate(_JS_STD_TIMES) or []
    if not slots:
        _log("하루 단위 상품 — 시간 선택 없이 진행")
        return DAY_UNIT, []
    for s in slots:
        if s["off"]:
            continue
        page.locator(f'[data-ab-time="{s["i"]}"]').first.click(timeout=2500)
        if _poll_until(page, lambda: page.evaluate(_JS_STD_TIME_PICKED, s["i"]), 2000, 100):
            picked = f"{s['h']:02d}:{s['mm']:02d}" if s["h"] is not None else DAY_UNIT
            _log(f"하루 단위 상품 — 화면의 '{s['text']}' 선택")
            return picked, slots
    return None, slots


def _std_select_time(page, wanted_times: list) -> tuple[str | None, list]:
    """(선택한 시간 "HH:MM", 페이지 시간대 목록). 오전/오후·24시간 표기를 같은 시각으로 본다."""
    _poll_until(page, lambda: page.locator(_STD_TIME_ITEM).count() > 0, 6000, 100)
    slots = page.evaluate(_JS_STD_TIMES) or []
    if not slots:
        return None, []
    page_has_ampm = any(s["ampm"] for s in slots)
    for t in wanted_times:
        th, tm = (int(x) for x in t.split(":"))
        match = [s for s in slots if s["h"] == th and s["mm"] == tm]
        if not match and not page_has_ampm and th > 12:
            # 오전/오후 표기 없이 "4:00"처럼 12시간제로만 적힌 화면 — 오후로 본다
            match = [s for s in slots if s["h"] == th - 12 and s["mm"] == tm]
        for s in match:
            if s["off"]:
                continue
            page.locator(f'[data-ab-time="{s["i"]}"]').first.click(timeout=2500)
            # 클릭하면 목록이 다시 그려져 표시 속성이 사라지므로 순번으로 다시 찾는다
            took = _poll_until(page, lambda: page.evaluate(_JS_STD_TIME_PICKED, s["i"]), 2000, 100)
            if took:
                _log(f"시간대 선택: '{s['text']}' = {t}")
                return t, slots
            _log(f"'{s['text']}'을(를) 눌렀지만 선택 표시가 생기지 않음 — 다음 후보")
    return None, slots


_JS_STD_NEXT_READY = r"""(sel) => {
    const b = Array.from(document.querySelectorAll(sel)).find(e => e.getClientRects().length);
    return !!b && !b.disabled && !Array.from(b.classList).some(c => c.startsWith('NextButton__disabled'));
}"""

# 수량 섹션: 첫 번째 수량 조절기의 현재 값과 + 버튼 상태
_JS_STD_COUNT = r"""() => {
    const sec = document.querySelector('.section_option');
    if (!sec) return null;
    const starts = (el, p) => !!el && Array.from(el.classList).some(c => c.startsWith(p));
    const plus = Array.from(sec.querySelectorAll('button')).find(b => starts(b, 'Count__btn_plus'));
    const num = Array.from(sec.querySelectorAll('span')).find(s => starts(s, 'Count__num'));
    return {
        value: num ? parseInt((num.textContent || '').replace(/[^\d]/g, ''), 10) : null,
        plus: !!plus,
        plusOff: !plus || plus.disabled || starts(plus, 'Count__disabled'),
    };
}"""


def _std_set_count(page, count: int) -> str:
    """수량 섹션이 있으면 count까지 + 를 누른다. 반환: 로그용 설명."""
    st = page.evaluate(_JS_STD_COUNT)
    if not st:
        return "수량 섹션 없음"
    value = st.get("value") or 0
    plus = page.locator(".section_option " + _cls_starts("Count__btn_plus", "button")).first
    while value < count:
        if st.get("plusOff"):
            return f"수량 {value}매 (요청 {count}매, 더 늘릴 수 없음)"
        before = value
        plus.click(timeout=2000)
        _poll_until(page, lambda: ((page.evaluate(_JS_STD_COUNT) or {}).get("value") or 0) != before, 1500, 80)
        st = page.evaluate(_JS_STD_COUNT) or {}
        value = st.get("value") or 0
        if value == before:
            return f"수량 {value}매 (+ 클릭이 반영되지 않음, 요청 {count}매)"
    return f"수량 {value}매"


_JS_STD_REQUEST_PAGE = r"""(sel) => {
    const h = document.querySelector('h1 > a');
    const onPage = !!h && (h.textContent || '').replace(/\s+/g, '') === '예약하기';
    const b = document.querySelector(sel);
    return {
        onPage,
        button: !!b && !!b.getClientRects().length,
        ready: !!b && !b.disabled && !b.classList.contains('disabled'),
        label: b ? (b.textContent || '').replace(/\s+/g, ' ').trim() : '',
        cls: b ? b.className : '',
        date: ((document.querySelector('.section_booking_info .desc.date') || {}).innerText || '')
              .replace(/\s+/g, ' ').trim(),
    };
}"""


def _std_request_page(page, wait_ms: int = 12000) -> dict:
    """예약 창(h1>a '예약하기')이 로딩을 마치고 btn_request가 활성화될 때까지 기다린 상태."""
    _poll_until(page, lambda: (page.evaluate(_JS_STD_REQUEST_PAGE, _STD_REQUEST) or {}).get("button"),
                wait_ms, 150)
    _wait_loaded(page, 5000)
    # 로딩 중에는 btn_request에 disabled 클래스가 잠깐 붙는다 — 풀릴 때까지
    _poll_until(page, lambda: (page.evaluate(_JS_STD_REQUEST_PAGE, _STD_REQUEST) or {}).get("ready"),
                5000, 150)
    try:
        return page.evaluate(_JS_STD_REQUEST_PAGE, _STD_REQUEST) or {}
    except Exception:
        return {}


def _md_hm(text: str) -> tuple[int, int, int, int] | None:
    """"10. 10. (토) 오후 4:30" → (10, 10, 16, 30). 시각이 없으면 시·분은 -1."""
    m = re.search(r"(\d{1,2})\s*\.\s*(\d{1,2})\s*\.", text or "")
    if not m:
        return None
    hh = mi = -1
    tm = re.search(r"(오전|오후)?\s*(\d{1,2})\s*:\s*(\d{2})", text[m.end():])
    if tm:
        hh, mi = int(tm.group(2)), int(tm.group(3))
        if tm.group(1) == "오후" and hh < 12:
            hh += 12
        elif tm.group(1) == "오전" and hh == 12:
            hh = 0
    return int(m.group(1)), int(m.group(2)), hh, mi


def _visible_notice(page) -> str:
    """화면에 뜬 레이어 알림 문구 (회차 소진 등)."""
    try:
        return page.evaluate(r"""() => {
            for (const el of document.querySelectorAll(
                    '[role="alertdialog"],[role="dialog"],[class*="Popup" i],[class*="layer" i],[class*="Modal" i],[class*="toast" i]')) {
                if (!el.getClientRects().length) continue;
                const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
                if (t && t.length < 200) return t;
            }
            return '';
        }""") or ""
    except Exception:
        return ""


def _std_book(page, url: str, datekey: str, wanted_times: list, count: int,
              dry_run: bool, shots: list, result, acct_label: str) -> dict:
    """표준 예약 화면에서 날짜 → 시간 → 수량 → 다음 → 예약하기 → 완료 확인까지."""
    dialogs: list = []

    def on_dialog(d):
        dialogs.append(d.message)
        try:
            d.accept()
        except Exception:
            pass

    page.on("dialog", on_dialog)
    start_url = _with_start_date(url, datekey)
    max_rounds = 3     # 회차 소진으로 튕기면 처음 화면부터 다시 (같은 날짜·요청 시간 안에서)
    last_fail = ""
    # 남은 후보 시간 (시간순). 예약 버튼까지 눌렀다가 실패한 시간은 빼고 다음 시간으로 간다
    # — 화면에 아직 '가능'으로 남아 있어도 같은 회차를 다시 누르지 않는다 (1시 실패 → 1시 반).
    candidates = list(wanted_times)
    # 하루 단위 상품(넷플 잔치 등): 고를 시간대가 없다. 종전에는 이 경우를 몰라 워커가
    # "예약할 시간대가 없습니다"로 매번 시도도 못 하고 끝났다 (2026-10-20, 37회 연속).
    day_unit = list(wanted_times) == [DAY_UNIT]
    for rnd in range(1, max_rounds + 1):
        if rnd > 1:
            if not candidates:
                break
            _log(f"처음 화면부터 다시 시도 ({rnd}/{max_rounds}, 남은 후보 {candidates}) — 직전: {last_fail}")
            page.goto(start_url, wait_until="load", timeout=25000)
        _wait_loaded(page)

        ok, why = _std_select_date(page, datekey)
        if not ok:
            _shot(page, "date_fail", shots, always=True)
            return result(False, f"날짜를 선택하지 못함: {why}")
        _shot(page, "02_date", shots)

        if day_unit:
            booked_time, slots = _std_pick_day_unit(page)
            if not booked_time:
                _shot(page, "time_fail", shots, always=True)
                shown = ", ".join(f"{s['text']}(마감)" for s in slots[:12])
                return result(False, f"하루 단위 상품인데 화면의 선택지가 모두 마감 ({shown})",
                              unbookable=True)
        else:
            booked_time, slots = _std_select_time(page, candidates)
        if not booked_time and rnd > 1:
            _shot(page, "time_fail", shots, always=True)
            return result(False, f"확정 실패 후 남은 시간 {candidates}도 선택 불가 — 직전: {last_fail}")
        if not booked_time:
            _shot(page, "time_fail", shots, always=True)
            shown = ", ".join(f"{s['text']}{'(마감)' if s['off'] else ''}" for s in slots[:12]) or "(시간대 없음)"
            _log(f"페이지 시간대: {shown}")
            blocked = [t for t in wanted_times
                       if any(s["off"] and [s["h"], s["mm"]] == [int(x) for x in t.split(":")] for s in slots)]
            if blocked:
                return result(False, f"시간대 {blocked}이(가) 예약 페이지에서 선택 불가 상태 "
                                     f"(매진·마감) — 계정을 바꿔도 동일", unbookable=True)
            return result(False, f"시간대 {wanted_times} 중 선택 가능한 것이 없음 (페이지: {shown})")
        _shot(page, "03_time", shots)

        # 시간 선택 뒤 수량 섹션이 생기거나, 바로 '다음'이 활성화된다
        _poll_until(page, lambda: page.evaluate(_JS_STD_COUNT) is not None
                    or page.evaluate(_JS_STD_NEXT_READY, _STD_NEXT), 3000, 100)
        qty = _std_set_count(page, count)
        _log(qty)
        if not _poll_until(page, lambda: page.evaluate(_JS_STD_NEXT_READY, _STD_NEXT), 4000, 100):
            _shot(page, "next_disabled", shots, always=True)
            return result(False, f"'다음' 버튼이 활성화되지 않음 ({qty})", booked_time)
        page.locator(_STD_NEXT).first.click(timeout=2500)
        _log("'다음' 클릭")

        st = _std_request_page(page)
        _shot(page, "04_request", shots)
        if _is_login_page(page):
            return result(False, f"예약 단계에서 로그인 요구 — {acct_label} 쿠키 만료됨", booked_time)
        if not st.get("onPage") or not st.get("button"):
            _log_clickables(page, "예약 창 아님")
            _shot(page, "request_fail", shots, always=True)
            return result(False, "'다음' 뒤 예약 창(h1 '예약하기' + 예약 버튼)이 뜨지 않음", booked_time)

        # 마지막 안전장치: 예약 창에 적힌 일정이 요청과 같은지
        st["date"] = re.sub(r"\)(?=\S)", ") ", st.get("date") or "")   # "(토)오후 4:00" → "(토) 오후 4:00"
        want_md = (int(datekey[5:7]), int(datekey[8:10]))
        got = _md_hm(st.get("date") or "")
        if got and (got[0], got[1]) != want_md:
            _shot(page, "date_mismatch", shots, always=True)
            return result(False, f"예약 창의 일정이 요청과 다름 (화면: {st.get('date')} / 요청: {datekey})",
                          booked_time)
        if got and got[2] >= 0 and booked_time != DAY_UNIT and f"{got[2]:02d}:{got[3]:02d}" != booked_time:
            _shot(page, "time_mismatch", shots, always=True)
            return result(False, f"예약 창의 시간이 요청과 다름 (화면: {st.get('date')} / 선택: {booked_time})",
                          booked_time)

        if dry_run:
            _shot(page, "dryrun_stop", shots, always=True)
            if not st.get("ready"):
                return result(False, f"[드라이런] 예약 버튼이 활성화되지 않음 (class='{st.get('cls')}')",
                              booked_time)
            return result(True, f"[드라이런] 최종 확정 직전 중단 — 일정 '{st.get('date')}', "
                                f"{qty}, 확정 버튼: '{st.get('label')}' (button.btn_request)", booked_time)

        dialogs.clear()
        page.locator(_STD_REQUEST).first.click(timeout=3000)
        _log(f"'{st.get('label')}' 클릭")
        # 완료 화면이 뜨거나, 회차 소진 등의 알림이 뜨면 (그때는 바로 다음 시도로) 즉시 멈춘다
        _poll_until(page, lambda: _STD_DONE_PARAM in page.url or dialogs, 15000, 100)
        if _STD_DONE_PARAM in page.url:
            return _std_done(page, datekey, booked_time, shots, result)

        notice = "; ".join(dialogs) or _visible_notice(page)
        _shot(page, f"request_fail_{rnd}", shots, always=True)
        last_fail = f"{booked_time} " + (notice or "완료 화면으로 넘어가지 않음")
        _log(f"예약 실패 알림: {last_fail}")
        # 하루 단위는 고를 다른 시간이 없다 / 화면에서 고른 시간이 후보 목록에 없을 수 있다
        candidates = (candidates[candidates.index(booked_time) + 1:]
                      if booked_time in candidates else [])
        if _is_login_page(page):
            return result(False, f"확정 단계에서 로그인 요구 — {acct_label} 쿠키 만료됨", booked_time)
    return result(False, f"확정 단계 실패: {last_fail} — 수동 확인 필요(예약됐을 수도 있음)")


def _std_done(page, datekey: str, booked_time: str, shots: list, result) -> dict:
    """예약 완료 화면(popup=bookingCompletion)에서 일시를 읽어 "10/10 16:30" 형태로 남긴다."""
    _poll_until(page, lambda: page.locator(_STD_DONE_DATE).count() > 0, 5000, 150)
    _shot(page, "07_success", shots, always=True)
    raw = ""
    try:
        raw = re.sub(r"\s+", " ", page.locator(_STD_DONE_DATE).first.inner_text(timeout=2000)).strip()
    except Exception:
        pass
    got = _md_hm(raw)
    if got and got[2] >= 0:
        label = f"{got[0]}/{got[1]} {got[2]:02d}:{got[3]:02d}"
    else:
        label = f"{int(datekey[5:7])}/{int(datekey[8:10])} {booked_time}"
    m = re.search(r"/bookings/(\d+)", page.url)
    no = m.group(1) if m else ""
    _log(f"완료 화면 확인 — {raw or page.url}")
    res = result(True, f"{label} 예약 성공" + (f" (예약번호 {no})" if no else ""), booked_time,
                 evidence=f"완료 URL {_STD_DONE_PARAM}", confirm_no=no)
    res["booked_label"] = label
    return res


# 로그인 상태 판정: 로그인된 예약 페이지는 하단에 "로그아웃"이, 아니면 "로그인" 버튼이 있다
# (2026-10-16 어바웃톤 진단: 쿠키를 넣은 페이지 본문에 "로그아웃 전체 서비스"가 찍혔다).
_JS_LOGIN_STATE = r"""() => {
    const t = (document.body ? document.body.innerText : '').replace(/\s+/g, '');
    if (t.includes('로그아웃')) return 'in';
    const out = Array.from(document.querySelectorAll('button, a')).some(
        el => el.getClientRects().length && (el.innerText || '').replace(/\s+/g, '') === '로그인');
    return out ? 'out' : null;
}"""


def check_login(url: str, cookie_str, account: int | None = None) -> dict:
    """이 계정 쿠키로 예약 페이지에 로그인된 상태로 들어가지는지 확인한다 (예약은 하지 않음).

    {"account", "ok": True/False/None(판정 불가), "message"}
    """
    acct_label = f"계정{account}" if account else "계정?"
    if account in ACCOUNT_NICKNAMES:
        acct_label += f"({ACCOUNT_NICKNAMES[account]})"
    elif account in ACCOUNT_NAMES:
        acct_label += f"({ACCOUNT_NAMES[account]})"
    _tls.acct = acct_label

    def out(ok, message):
        return {"account": account, "label": acct_label, "ok": ok, "message": message}

    if not cookie_str or not _has_login_token(cookie_str):
        return out(False, "쿠키에 로그인 토큰(NID_AUT/NID_SES)이 없음")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return out(None, "playwright 미설치")
    launch_kwargs = {"headless": True}
    exe = os.environ.get("AUTO_BOOK_CHROMIUM", "").strip()
    if exe:
        launch_kwargs["executable_path"] = exe
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            try:
                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                               "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                    locale="ko-KR")
                context.add_cookies(_parse_cookies(cookie_str))
                page = context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=25000)
                seen = {"st": None}

                def judged() -> bool:
                    if _is_login_page(page):
                        seen["st"] = "out"
                    else:
                        seen["st"] = page.evaluate(_JS_LOGIN_STATE)
                    return seen["st"] is not None

                _poll_until(page, judged, 10000, 250)
                if seen["st"] == "in":
                    return out(True, "로그인 정상")
                if seen["st"] == "out":
                    shots: list = []
                    _shot(page, "cookie_expired", shots, always=True)
                    return out(False, "로그인 안 된 상태 — 쿠키 만료")
                return out(None, f"로그인 여부를 판정하지 못함 (페이지: {page.url[:80]})")
            finally:
                browser.close()
    except Exception as exc:
        return out(None, f"확인 중 오류: {exc}")


def try_book(url: str, datekey: str, wanted_times: list, count: int = 1,
             cookie_str: str | None = None, account: int | None = None,
             budget_sec: float | None = None, open_at: datetime | None = None) -> dict:
    """예약 시도. wanted_times는 우선순위 순 시간 목록 (예: ["15:00", "16:00"]).

    cookie_str 미지정 시 사용 가능한 첫 계정의 쿠키 사용.

    open_at: 예약 오픈 시각. 주면 브라우저·로그인·페이지를 미리 띄워 둔 채 그 시각까지
    기다렸다가 정각에 페이지를 다시 불러 바로 예약한다. 오픈 직후 수십 초 만에 끝나는
    선착순은 오픈 뒤에 브라우저를 띄우기 시작해서는 잡을 수 없다 (2026-10-16 어바웃톤:
    17:00 오픈, 300석이 41초 안에 매진)."""
    shots: list = []
    t0 = time_mod.time()
    dry_run = os.environ.get("AUTO_BOOK_DRY_RUN", "").strip() in ("1", "true", "yes")
    if cookie_str is None:
        accounts = get_accounts()
        if accounts:
            account, cookie_str = accounts[0]
        else:
            cookie_str = ""
    acct_label = f"계정{account}" if account else ("비로그인" if not cookie_str else "계정?")
    if account in ACCOUNT_NICKNAMES:
        acct_label += f"({ACCOUNT_NICKNAMES[account]})"
    elif account in ACCOUNT_NAMES:
        acct_label += f"({ACCOUNT_NAMES[account]})"
    _tls.acct = acct_label

    def result(success: bool, message: str, booked_time: str | None = None,
               unbookable: bool = False, evidence: str = "", confirm_no: str = "") -> dict:
        # elapsed: 이 계정 시도에 걸린 초. 어디서 늦어지는지 로그로 추적하기 위한 값.
        # unbookable: 페이지가 그 슬롯을 "선택 불가"로 표시 — 계정을 바꿔도, 곧 다시
        #             시도해도 결과가 같다는 신호 (워커·모니터가 백오프에 쓴다).
        # evidence/confirm_no: 완료로 판정한 근거와 예약번호. 성공 기록은 이후 시도를
        #             멈추게 하므로 "무엇을 보고 성공이라 했는지"가 남아 있어야 한다.
        return {"success": success, "message": message, "booked_time": booked_time,
                "dry_run": dry_run, "screenshots": shots, "account": account,
                "unbookable": unbookable, "evidence": evidence, "confirm_no": confirm_no,
                "elapsed": round(time_mod.time() - t0, 1),
                # at: 이 계정 시도가 끝난 시각 — 여러 계정이 한 번에 기록돼도 계정별로 구분된다
                "at": datetime.now(KST).isoformat(timespec="seconds")}

    def done(ev: tuple[str, str] | None) -> dict:
        """완료 판정 → 성공 결과. 근거와 예약번호를 메시지·기록에 함께 남긴다."""
        why, no = ev or ("완료 화면", "")
        _log(f"완료 화면 확인 — {why}")
        tail = f", 예약번호 {no}" if no else ""
        return result(True, f"예약 완료 ({datekey} {booked_time}{tail})", booked_time,
                      evidence=why, confirm_no=no)

    if not cookie_str:
        # 드라이런은 비로그인으로도 날짜/시간 선택 검증까지 진행 가능
        if not dry_run:
            return result(False, "로그인 쿠키 없음 — NAVER_COOKIES_1~5 시크릿을 설정하세요")
        _log("쿠키 없음 → 비로그인 드라이런 (날짜/시간 선택 검증까지만)")
    elif not _has_login_token(cookie_str):
        if not dry_run:
            return result(False, f"{acct_label} 쿠키에 NID_AUT/NID_SES 없음 — 로그인 상태 쿠키 필요")
        _log(f"{acct_label} 쿠키에 로그인 토큰 없음 → 드라이런이므로 계속 진행")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return result(False, "playwright 미설치")

    launch_kwargs = {"headless": True}
    exe = os.environ.get("AUTO_BOOK_CHROMIUM", "").strip()
    if exe:
        launch_kwargs["executable_path"] = exe

    _log(f"예약 시도 시작 [{acct_label}]: {datekey} {wanted_times} (인원 {count}){' [드라이런]' if dry_run else ''}")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            try:
                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                               "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                    locale="ko-KR",
                )
                if cookie_str:
                    context.add_cookies(_parse_cookies(cookie_str))
                _install_fast_routes(context)
                page = context.new_page()
                start_url = _with_start_date(url, datekey)
                if open_at is not None:
                    # 브라우저 기동·쿠키·TLS 연결을 오픈 전에 끝내 두고, 쿠키 만료도 미리 가린다
                    page.goto(start_url, wait_until="domcontentloaded", timeout=25000)
                    if _is_login_page(page):
                        _shot(page, "login_required", shots, always=True)
                        return result(False, f"오픈 전 확인: 네이버 로그인 페이지로 리다이렉트 — "
                                             f"{acct_label} 쿠키 만료됨")
                    left = (open_at - datetime.now(KST)).total_seconds()
                    _log(f"오픈 대기 — 로그인·페이지 준비 완료, {open_at.strftime('%H:%M:%S')}까지 "
                         f"{max(left, 0):.0f}초 대기")
                    if left > 0:
                        time_mod.sleep(left)
                    _log("오픈 시각 — 예약 시작")
                    t0 = time_mod.time()     # 걸린 시간은 오픈 시각부터 잰다
                # load(모든 리소스 완료) + 고정 3초 대신, DOM이 오면 바로 받아서
                # 달력/시간 UI가 그려지는 즉시 진행한다.
                def page_problem() -> tuple[str, str] | None:
                    """예약을 진행할 수 없는 페이지면 (스크린샷 태그, 사유)를 돌려준다.

                    상품 페이지(/items/)에서 업체 홈 등으로 밀려나면 달력도 시간대도
                    없으므로, 찾아 헤매지 말고 바로 다음 계정으로 넘어가야 한다.
                    """
                    if _is_login_page(page):
                        return "login_required", "네이버 로그인 페이지로 리다이렉트 — NAVER_COOKIES 만료됨"
                    if "/error/" in page.url:
                        return "page_closed", "예약 페이지가 닫혀 있음 (에러 페이지 리다이렉트)"
                    if "/items/" in url and "/items/" not in page.url:
                        return "redirected", f"예약 화면으로 진입하지 못함 (리다이렉트: {page.url})"
                    return None

                page.goto(start_url, wait_until="domcontentloaded", timeout=25000)
                # 리다이렉트는 URL만 보면 알 수 있다 — UI를 기다리며 몇 초 버리기 전에 먼저 판정
                problem = page_problem()
                if not problem and open_at is not None and not _wait_open(page, start_url):
                    _shot(page, "not_open", shots, always=True)
                    return result(False, "오픈 시각이 지났는데 예약 화면이 열리지 않음 (45초간 새로고침)")
                if not problem:
                    _wait_booking_ui(page)
                    problem = page_problem()         # 로딩 중 뒤늦게 이동하는 경우까지
                if problem:
                    _shot(page, problem[0], shots, always=True)
                    return result(False, problem[1])
                _log(f"페이지 준비 완료 ({time_mod.time() - t0:.1f}초)")
                if cookie_str and _looks_logged_out(page):
                    _log(f"주의: 페이지에 '로그인' 버튼이 보임 — {acct_label} 쿠키가 만료됐을 수 있음")

                _shot(page, "01_landing", shots)

                if _std_page(page):
                    return _std_book(page, url, datekey, wanted_times, count,
                                     dry_run, shots, result, acct_label)

                # 표준 달력 구조가 아닌 화면 — 범용 탐색으로 진행
                picked, reason = _select_date(page, datekey)
                if picked:
                    _shot(page, "02_date", shots)
                elif reason == "no_calendar":
                    # 달력이 없는 페이지 — URL의 startDate로 이미 그 날짜가 열려 있을 수 있다.
                    # 다만 화면이 다른 날짜를 선택 중이면 그대로 진행하면 안 된다.
                    conflict = _selected_conflict(page, datekey)
                    if conflict:
                        _shot(page, "date_mismatch", shots, always=True)
                        _dump_dom_debug(page, "date_mismatch")
                        return result(False, f"날짜를 선택하지 못함 — {conflict}")
                    _log("달력 영역이 없는 페이지 — URL로 열린 날짜 그대로 진행")
                else:
                    # 다른 달의 시간대를 눌러 엉뚱한 날짜를 예약하는 사고를 막기 위해 여기서 중단한다.
                    _log(f"날짜 선택 실패 — {reason}")
                    _shot(page, "date_fail", shots, always=True)
                    _dump_dom_debug(page, "date_fail")
                    return result(False, f"날짜를 선택하지 못함: {reason}")

                if list(wanted_times) == [DAY_UNIT]:
                    booked_time = DAY_UNIT      # 하루 단위 상품 — 시간 선택 단계 없음
                    _log("하루 단위 상품 — 시간 선택 없이 진행")
                else:
                    booked_time = _select_time(page, wanted_times)
                if not booked_time:
                    blocked = _blocked_slots(page, wanted_times)
                    _shot(page, "time_fail", shots, always=True)
                    _dump_dom_debug(page, "time_fail")
                    if blocked:
                        # 칸은 떠 있는데 누를 수 없는 상태 — 계정을 바꿔도 같다
                        return result(False, f"시간대 {blocked}이(가) 예약 페이지에서 선택 불가 상태 "
                                             f"(매진·마감) — 계정을 바꿔도 동일", unbookable=True)
                    return result(False, f"시간대 {wanted_times} 중 선택 가능한 것이 없음 (이미 선점됐을 수 있음)")
                _log(f"시간대 선택: {booked_time} ({time_mod.time() - t0:.1f}초)")
                _shot(page, "03_time", shots)

                qty = _ensure_quantity(page, count)
                _log(qty or ("수량 조절기 없음 — 기본 수량으로 진행" if count > 1 else "수량 조절기 없음"))
                _check_agreements(page)

                url_before_next = page.url
                clicked = _click_cta(page, _NEXT_BUTTON_TEXTS)
                if not clicked:
                    _log_clickables(page, "진행 버튼 없음")
                    _shot(page, "cta_fail", shots, always=True)
                    _dump_dom_debug(page, "cta_fail")
                    return result(False, "예약 진행 버튼을 찾지 못함")
                _log(f"진행 버튼 클릭: '{clicked}'")
                # 다음 화면이 실제로 뜰 때까지 (URL 변경·눌렀던 버튼 소멸·완료·로그인) — 최대 5초.
                # 예전엔 확정 버튼 후보('다음')가 보이면 바로 넘어갔는데, 그건 방금 누른
                # 바로 그 버튼이라 화면이 그대로여도 즉시 통과했다.
                moved = _poll_until(page, lambda: _left_stage(page, url_before_next)
                                    or _success_evidence(page) or _is_login_page(page), 5000, 150)
                if moved:
                    _poll_until(page, lambda: _success_evidence(page) or _is_login_page(page)
                                or _has_any_button(page, _FINAL_BUTTON_TEXTS), 3000)
                _shot(page, "04_after_next", shots)
                if not moved:
                    logged_out = _looks_logged_out(page)
                    _log(f"'{clicked}'을(를) 눌렀지만 화면이 넘어가지 않음"
                         + (" — 페이지에 '로그인' 버튼이 보임 (쿠키 만료 의심)" if logged_out else ""))
                    _log_clickables(page, "넘어가지 않은 화면")
                    if dry_run:
                        _shot(page, "next_stuck", shots, always=True)
                        _dump_dom_debug(page, "next_stuck")
                        why = (f"{acct_label} 로그인 안 된 상태로 보임 — 쿠키 갱신 필요" if logged_out
                               else "필수 입력/선택이 남았거나 버튼 클릭이 먹지 않음")
                        return result(False, f"[드라이런] '{clicked}'을(를) 눌렀지만 다음 화면으로 "
                                             f"넘어가지 않음 — {why}", booked_time)

                if _is_login_page(page):
                    if dry_run and not cookie_str:
                        return result(True, "[드라이런] 로그인 페이지 도달 — 날짜/시간 선택 검증 완료, 실제 예약엔 로그인 쿠키 필요", booked_time)
                    if dry_run:
                        # 쿠키를 줬는데 로그인으로 튕겼다 = 실제 예약도 여기서 실패한다
                        return result(False, f"[드라이런] 로그인 페이지로 튕김 — {acct_label} 쿠키 만료됨 (쿠키 갱신 필요)", booked_time)
                    return result(False, f"예약 단계에서 로그인 요구 — {acct_label} 쿠키 만료됨")

                # 이미 완료됐는지 (1단계 예약인 경우)
                ev = _success_evidence(page)
                if ev:
                    _shot(page, "05_done", shots, always=True)
                    return done(ev)

                # 2단계: 예약 확인/동의 페이지
                # 확정 버튼을 누르기 전 마지막 안전장치 — 화면에 적힌 날짜가 요청과 다르면 멈춘다
                conflict = _page_date_conflict(page, datekey)
                if conflict:
                    _shot(page, "date_mismatch", shots, always=True)
                    _dump_dom_debug(page, "date_mismatch")
                    return result(False, f"날짜를 선택하지 못함 — {conflict}")

                # 계정별로 오래 붙잡지 않도록 타임아웃 단축 (다계정 스윕이 5분씩 걸리던 원인).
                # budget_sec이 주어지면(모니터 안에서의 선시도) 남은 예산 안에서만 확정을 기다린다.
                confirm_wait = 18.0
                if budget_sec:
                    left = budget_sec - (time_mod.time() - t0)
                    confirm_wait = max(6.0, min(confirm_wait, left))
                deadline = time_mod.time() + confirm_wait
                step = 0
                final_clicks = 0
                while time_mod.time() < deadline:
                    step += 1
                    if step == 1 and qty is None and count > 1:
                        # 첫 화면에 수량 조절기가 없었다면 확인 화면에 있을 수 있다
                        qty = _ensure_quantity(page, count)
                        if qty:
                            _log(f"확인 화면에서 {qty}")
                    _check_agreements(page)
                    if dry_run:
                        # 실제 예약이 누를 버튼과 똑같은 탐색으로 확인한다. 못 찾으면
                        # 실제 예약도 여기서 실패하므로 드라이런도 실패로 보고해야 한다
                        # (예전엔 'None'을 찍고도 성공이라 해서 문제를 가렸다).
                        _poll_until(page, lambda: _find_cta(page, _FINAL_BUTTON_TEXTS) is not None, 4000, 250)
                        final = _find_cta(page, _FINAL_BUTTON_TEXTS)
                        _log_clickables(page, "확정 화면")
                        _shot(page, "dryrun_stop", shots, always=True)
                        if not final:
                            _dump_dom_debug(page, "dryrun_no_final")
                            return result(False, "[드라이런] 확정 화면에서 확정 버튼을 찾지 못함 "
                                                 "— 실제 예약이었다면 여기서 실패 (로그의 '화면의 버튼들' 확인)",
                                          booked_time)
                        return result(True, f"[드라이런] 최종 확정 직전 중단 — 확정 버튼: "
                                            f"'{final['label']}' ({final['tag']})", booked_time)
                    clicked = _click_cta(page, _FINAL_BUTTON_TEXTS)
                    if clicked:
                        final_clicks += 1
                        _log(f"확정 버튼 클릭: '{clicked}'")
                        # 완료 화면이 뜨면 즉시 성공 처리 — 최대 2.5초
                        _poll_until(page, lambda: _success_evidence(page) or _is_login_page(page), 2500)
                        _shot(page, f"06_after_final_{step}", shots)
                        ev = _success_evidence(page)
                        if ev:
                            _shot(page, "07_success", shots, always=True)
                            return done(ev)
                        if _is_login_page(page):
                            if dry_run and not cookie_str:
                                return result(True, "[드라이런] 로그인 페이지 도달 — 날짜/시간 선택 검증 완료, 실제 예약엔 로그인 쿠키 필요", booked_time)
                            if dry_run:
                                # 쿠키를 줬는데 로그인으로 튕겼다 = 실제 예약도 여기서 실패한다
                                return result(False, f"[드라이런] 로그인 페이지로 튕김 — {acct_label} 쿠키 만료됨 (쿠키 갱신 필요)", booked_time)
                            return result(False, f"확정 단계에서 로그인 요구 — {acct_label} 쿠키 만료됨")
                    else:
                        # 확정 버튼이 아직 없음 — 완료 화면이 뜨는지 보며 대기
                        if _poll_until(page, lambda: _success_evidence(page), 1500, 250):
                            _shot(page, "07_success", shots, always=True)
                            return done(_success_evidence(page))

                # 확정 실패 — 다음 진단을 위해 확정 페이지 구조를 반드시 남긴다
                _log_clickables(page, "확정 실패")
                _shot(page, "timeout", shots, always=True)
                _dump_dom_debug(page, "confirm_fail")
                hint = "확정 버튼을 찾지 못함 (동의 미완료 가능)" if final_clicks == 0 else "확정 후 완료 페이지 미감지"
                return result(False, f"확정 단계 실패: {hint} — 수동 확인 필요(예약됐을 수도 있음)")
            finally:
                browser.close()
    except Exception as exc:
        return result(False, f"자동 예약 중 예외: {exc}")
