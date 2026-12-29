"""
네이버 예약 자리 모니터 — GitHub Actions 클라우드 버전
monitors.json 파일에서 설정 읽기 (enabled 필드로 항목별 ON/OFF)

자동예약은 이 프로세스에서 직접 실행하지 않는다. 예약 가능 슬롯을 발견하면
autobook.yml 워크플로(auto_book_worker.py)를 디스패치하고 바로 다음 감시 주기로
넘어가므로, 예약을 시도하는 몇 분 동안에도 감시가 멈추지 않는다. 워커의 결과는
auto_book_state.json을 통해 되돌려 받는다 (sync_auto_book_state).

로그는 상태가 바뀔 때만 남긴다. 같은 자리 상황이 이어지는 회차는 줄을 생략하고
회차 끝에 생략 건수만 한 줄로 요약한다 (log_state 참고).

예약창 열림/닫힘 확인(chromium)은 알릴 자리를 찾은 항목에만 한다. 자리가 없으면
🎉로도 🔒로도 알릴 게 없어 확인할 이유가 없다 (UrlGate 참고).

네이버가 속도 제한을 걸면 확인 주기를 단계적으로 늘렸다가(120→300초) 정상 회차가
이어지면 한 칸씩 되돌린다. 제한은 상태 코드(429/403)뿐 아니라 HTTP 200 본문의
errors[](BookingAPITooManyRequests)로도 오므로 둘 다 본다 (looks_rate_limited 참고).

업체 예약 마감 설정(bookingAvailableCode)은 일 단위(RI02)와 시간 단위(RI03)를 모두
반영한다. RI03이면 지금부터 N시간 안에 시작하는 회차는 재고가 남아 있어도 예약이
닫히므로 알림·자동예약에서 뺀다 — 예약 페이지도 그 회차의 버튼을 그리지 않는다.
조회에 실패하면 "제한 없음"이 아니라 "모름"으로 보고 직전 값을 유지한다
(booking_cutoffs / split_by_cutoff / _merge_restriction 참고).

날짜별 재고/예약 구성이 바뀌면 📊 줄을 변화마다 한 번씩 남긴다. 자리가 사라졌을 때
그게 팔린 것(예약 증가)인지 업체가 내린 것(재고 감소·시간대 삭제)인지 갈라 주므로,
자리 알림이 왜 안 나갔는지를 로그로 되짚을 수 있다.

이 중 알림(ntfy)이 나가는 건 업체가 자리를 넣고 뺀 회차뿐이다(📦 재고 변동). 그
회차에 예약까지 들어왔으면 한 알림에 섞지 않고 🎟️ 예약 발생을 따로 보낸다 — 섞으면
업체가 연 자리인지 남이 잡아간 자리인지 숫자를 읽어 내야 한다. 예약이 들고 난 것만
있는 회차는 알리지 않는다 — 자리가 새로 난 건 🎉 자리 알림이 이미 알리고, 예약이
차서 빠진 건 받아 봐야 할 게 없다. 그 회차도 📊 로그
줄은 그대로 남아, 자리가 언제 어떻게 없어졌는지 나중에 되짚을 수 있다
(_change_kind / note_stock_change 참고). 본문에는 재고·예약과 함께 잔여
(= 재고 - 예약, 지금 잡을 수 있는 자리 수)를 적는다. 알림(ntfy)은 같은 날짜에 자리
알림이 나가지 않은 회차에만 보낸다 — 한 사건에 두 번 울리면 정작 급한 자리 알림이
묻힌다 (note_stock_change 참고).

환경변수: NTFY_TOPIC (선택, monitors.json 값 override)
          CHECK_INTERVAL_SEC (회차 시작 간격의 최소값 — 한 회차가 더 걸리면 쉬지 않음), LOOP_HOURS
          LOG_DEDUP (0이면 종전처럼 매 회차 전부 출력)
          LOG_HEARTBEAT_MIN (변화가 없어도 이 간격마다 상태 줄 전체 재출력, 기본 60분)
          LOG_TICK_MIN (무변동이 이어질 때 살아 있음을 알리는 간격, 기본 10분)
          URL_RECHECK_SEC (열려 있는 항목의 예약창 재확인 간격, 기본 300초)
          STOCK_CHANGE_NTFY (0이면 재고·예약 변동을 로그로만 남기고 알림은 끔, 기본 켬)
          SCOPE_CHANGE_NTFY (감시 날짜/시간을 바꾼 회차의 알림, 기본 끔 — 내가 바꾼
                             것이라 알림받을 이유가 없다. 로그에는 그대로 남는다)
          STOCK_CHANGE_MAX_PARTS (재고·예약 변동 본문에 적을 시간대 개수 상한, 기본 8)
          RATE_LIMIT_RECOVER_ROUNDS (속도 제한 백오프를 한 칸 되돌리는 데 필요한
                                     연속 정상 회차 수, 기본 3)
          CALENDAR_CROSSCHECK (알림 직전 캘린더 교차확인, 기본 끔 — 엔드포인트가
                               HTML을 돌려주게 바뀌어 걸러 내는 게 없다)

기간이 지난 팝업은 monitors.json에서 자동으로 지운다 (ended_period / delete_ended_monitors 참고).

monitors.json 항목 선택 필드:
  booking_open_datetime  예약 오픈 일시 (ISO 형식, 예: "2026-06-01T20:00:00+09:00")
                         설정 시 해당 시각 이후 + 자리 있을 때만 알림 발송
  mute                   true면 이 항목의 알림(ntfy)만 끈다 (자동예약 알림은 예외 —
                         예약이 잡혔는지는 조용히 넘길 일이 아니다). 감시는 그대로 돌아
                         로그·재고 스냅샷·자동예약이 모두 살아 있다. 잠깐 조용히
                         두고 싶을 때 enabled=false 대신 쓴다 — enabled=false는
                         추적 자체를 멈춰서 그동안의 재고 변화가 통째로 빈다
                         (check_all의 항목별 ntfy_topic 참고)
"""

import base64
import builtins
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

GRAPHQL_URL = "https://m.booking.naver.com/graphql?opName=schedule"
HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Referer": "https://m.booking.naver.com/",
}

GITHUB_RAW_BASE = "https://raw.githubusercontent.com/DuckOnDesk/naver-booking-monitor/main"
GITHUB_RAW_URL = f"{GITHUB_RAW_BASE}/monitors.json"
GITHUB_RAW_REPROBE_URL = f"{GITHUB_RAW_BASE}/.schedule_reprobe_request.json"
SCHEDULE_CACHE_FILE = Path(__file__).parent / "schedule_cache.json"
ALERTED_FILE = Path(__file__).parent / "booking_alerted.json"
MONITORS_FILE = Path(__file__).parent / "monitors.json"
# 자동예약 워커(auto_book_worker.py)가 남기는 실행 결과. 모니터는 읽기만 한다.
AUTO_BOOK_STATE_FILE = Path(__file__).parent / "auto_book_state.json"
GITHUB_RAW_AUTOBOOK_STATE_URL = f"{GITHUB_RAW_BASE}/auto_book_state.json"
# 웹앱이 "운영 기간 초기화" 버튼으로 기록하는 재탐색 요청 파일.
# {"requests": {"<cache_key>": "<요청 시각 ISO>"}} 형태이며, 요청 시각이 캐시의
# checked_at보다 나중이면 TTL과 무관하게 즉시 재탐색한다.
REPROBE_REQUEST_FILE = Path(__file__).parent / ".schedule_reprobe_request.json"


def _env_num(name: str, default, cast=int):
    """설정하지 않은 저장소 변수를 안전하게 기본값으로 되돌린다.

    워크플로가 `SCHEDULE_CACHE_TTL_MIN: ${{ vars.X }}` 처럼 값을 넘길 때,
    저장소 변수가 없으면 환경변수가 '빈 문자열'로 들어온다. os.environ.get의
    기본값은 키가 없을 때만 쓰이므로 int("")가 그대로 터져 모듈 임포트 단계에서
    감시 전체가 죽는다 (실제로 그렇게 멈춘 적이 있다). 빈 값·잘못된 값은
    모두 기본값으로 처리하고, 잘못된 값일 때만 경고를 남긴다.
    """
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return cast(raw.strip())
    except ValueError:
        print(f"[경고] 환경변수 {name}={raw!r} 을(를) 숫자로 읽을 수 없어 기본값 {default} 사용", flush=True)
        return default


# 같은 슬롯 조합(signature)에 대한 자동 예약 최대 시도 횟수 (0 = 무제한:
# 예약 성공 / 슬롯 소멸 / 설정 OFF 전까지 계속 시도)
AUTO_BOOK_MAX_ATTEMPTS = _env_num("AUTO_BOOK_MAX_ATTEMPTS", 0)

# 실제 예약 시도는 별도 워크플로(autobook.yml → auto_book_worker.py)에서 돈다.
# 모니터는 디스패치만 하고 바로 다음 감시 주기로 넘어가므로, 예약을 시도하는
# 동안에도 감시가 멈추지 않는다.
AUTO_BOOK_WORKFLOW = os.environ.get("AUTO_BOOK_WORKFLOW", "autobook.yml")
# 디스패치한 실행이 이 시간(분) 안에 결과를 남기지 않으면 죽은 것으로 보고 재시도.
AUTO_BOOK_DISPATCH_TIMEOUT_MIN = _env_num("AUTO_BOOK_DISPATCH_TIMEOUT_MIN", 15)
# 예약 시작 시각(scheduled)이 정해진 항목은 이만큼 앞서 자동예약 워크플로를 띄운다.
# 러너 배정·브라우저 준비에 1~2분이 걸리고 큐가 밀리기도 해서 넉넉히 잡는다.
# 워커는 로그인·페이지까지 띄워 둔 채 정각까지 기다린다 (auto_book_worker.PREWAIT_MAX_MIN 이내).
AUTO_BOOK_PREWAIT_LEAD_MIN = _env_num("AUTO_BOOK_PREWAIT_LEAD_MIN", 8)
# 같은 항목은 시작 시각 이만큼 전에 계정 쿠키(로그인 상태)를 먼저 점검해 알린다.
# 만료된 쿠키는 갱신(naver_sync 로그인 → 시크릿 업로드)에 시간이 걸리므로 넉넉히 앞서 본다.
AUTO_BOOK_COOKIE_CHECK_LEAD_MIN = _env_num("AUTO_BOOK_COOKIE_CHECK_LEAD_MIN", 30)
# 예약 페이지가 "선택 불가"로 막은 슬롯을 다시 시도하기까지 쉬는 시간(분).
# API는 자리가 있다고 답하는데 페이지에서는 못 누르는 경우가 있어, 그대로 두면
# 같은 슬롯에 2분 간격으로 워크플로가 계속 뜬다 (실제로 15분에 14번 실행됐다).
# 기본은 0(쉬지 않음): 매진 직후 취소표가 바로 나오는 경우가 있어, 사용자가 끄기 전까지는
# 쉬지 않고 계속 시도하기로 했다 (2026-10-19). 실행 횟수가 부담되면 이 값을 올린다.
AUTO_BOOK_BLOCKED_BACKOFF_MIN = _env_num("AUTO_BOOK_BLOCKED_BACKOFF_MIN", 0)
# 자동예약 날짜 미지정 항목에서, 감시 대상 밖 날짜를 한 회차에 몇 개까지 추가 조회할지.
# (예약 기간이 아주 긴 항목이 한 회차의 API 호출을 독차지하지 않도록 하는 상한)
AUTO_BOOK_SWEEP_MAX = _env_num("AUTO_BOOK_SWEEP_MAX", 31)

# schedule_cache.json 항목의 유효 시간(분). 이 시간이 지난 항목은 루프 도중에도
# 다시 조회해 운영 기간 변경을 반영한다 (0 = 재탐색 끔 = 종전 동작).
SCHEDULE_CACHE_TTL_MIN = _env_num("SCHEDULE_CACHE_TTL_MIN", 60)
# 한 회차에 재탐색할 최대 항목 수. 캐시가 한꺼번에 만료돼도 루프가 멈추지 않도록
# 회차당 1건씩만 갱신해 자연스럽게 분산시킨다.
SCHEDULE_REPROBE_PER_ROUND = _env_num("SCHEDULE_REPROBE_PER_ROUND", 1)
# 운영 기간을 못 찾은 항목(종료됐거나 아직 날짜가 안 열린 팝업)의 재확인 주기(분).
NO_PERIOD_REPROBE_MIN = _env_num("NO_PERIOD_REPROBE_MIN", 10)
# 새로 추가된 항목을 찾으려고 monitors.json을 다시 읽는 간격(초). 회차 도중(항목 사이)과
# 회차 사이 대기 중에 모두 본다. 종전에는 회차 머리에서만 읽어, 회차가 4분쯤 걸리면
# 방금 추가한 항목이 다음 회차까지 기다렸다 (2026-09-29 센녹: 추가 10분 뒤 첫 알림).
NEW_ITEM_POLL_SEC = _env_num("NEW_ITEM_POLL_SEC", 20)
# 운영 기간이 바뀌었을 때 ntfy 알림까지 보낼지 (0 = 로그만 남김).
# 업체가 기간을 수시로 손대는 팝업(예: TFT 스탬프투어)이 있으면 알림이 계속 울려
# 정작 중요한 자리 알림이 묻힌다. 변경 내용은 로그에 그대로 남으므로 기본은 끔.
PERIOD_CHANGE_NTFY = os.environ.get("PERIOD_CHANGE_NTFY", "0") != "0"
# 속도 제한이 잡혔을 때 확인 주기를 단계적으로 늘리는 값(초). 앞에서부터 한 칸씩
# 올라가고, 정상 회차가 이어지면 같은 계단을 한 칸씩 내려와 원래 주기로 돌아온다.
RATE_LIMIT_BACKOFF_SEC = (120, 300)
# 몇 회차 연속으로 속도 제한이 없어야 주기를 한 칸 되돌릴지.
RATE_LIMIT_RECOVER_ROUNDS = _env_num("RATE_LIMIT_RECOVER_ROUNDS", 3)

# 알림 직전 캘린더 교차확인을 켤지. 기본은 끔 — 지금 이 확인은 아무 일도 못 한다.
# /calendars/{ym}가 JSON이 아니라 HTML 페이지를 돌려주게 바뀌어(2026-09-08 확인,
# content-type text/html) fetch_calendar_day_status는 항상 None(판단 불가)이고,
# 그 사이 알림만 요청 한 번(최대 10초)만큼 늦어진다. 하필 취소표가 났을 때라
# 가장 급한 순간이다. 엔드포인트를 다시 찾으면 이 값을 1로 되돌린다.
CALENDAR_CROSSCHECK = os.environ.get("CALENDAR_CROSSCHECK", "0") != "0"

# 재고/예약 구성이 바뀌었을 때 ntfy 알림까지 보낼지 (0 = 로그만 남김).
# 워크플로가 저장소 변수를 그대로 넘기므로, 변수를 안 만들었을 때 들어오는 빈
# 문자열은 기본값(켬)으로 되돌린다 (_env_num 주석 참고).
STOCK_CHANGE_NTFY = (os.environ.get("STOCK_CHANGE_NTFY") or "1").strip() != "0"
# 감시 날짜/시간(target_dates)을 바꾼 회차에 ntfy 알림까지 보낼지 (0 = 로그만 남김).
# 이 회차는 업체가 자리를 건드린 게 아니라 내가 감시 범위를 바꾼 것이라, 알림을 받아
# 봐야 이미 아는 이야기다. 바뀐 범위와 감시 중 시간대의 증감은 📊 로그 줄에 그대로
# 남으므로 나중에 되짚을 수 있다. 기본은 끔.
SCOPE_CHANGE_NTFY = os.environ.get("SCOPE_CHANGE_NTFY", "0") != "0"
# 알림 본문에 적을 시간대별 변경 내역의 최대 개수.
STOCK_CHANGE_MAX_PARTS = _env_num("STOCK_CHANGE_MAX_PARTS", 8)

_rate_limit_hits = 0  # 현재 루프 회차 중 속도 제한 발생 횟수 (상태 코드 + 본문 표식)
# 네이버 API 속도 제한 누적 횟수 (회차마다 되돌리지 않는다). check_all이 회차 시작 때
# 값을 기억해 두고, 회차 도중 늘면 남은 네이버 항목 조회를 접는다. 카카오는 따로
# _rate_limit_hits만 올리므로 여기 섞이지 않는다 — 카카오가 막혔다고 네이버를 접지 않게.
_naver_rate_limit_total = 0
# 회차 도중 네이버 속도 제한이 잡히면 그 회차의 남은 네이버 항목을 건너뛸지 (0 = 끔).
RATE_LIMIT_SKIP_ROUND = os.environ.get("RATE_LIMIT_SKIP_ROUND", "1") != "0"


def backoff_up(cur: int) -> int | None:
    """지금 주기보다 한 칸 긴 백오프 값. 이미 상한이면 None."""
    return next((s for s in RATE_LIMIT_BACKOFF_SEC if s > cur), None)


def backoff_down(cur: int, base: int) -> int:
    """지금 주기보다 한 칸 짧은 값. 더 내려갈 계단이 없으면 원래 주기."""
    lower = [s for s in RATE_LIMIT_BACKOFF_SEC if base < s < cur]
    return max(lower) if lower else base


def round_wait(interval: int, base_interval: int, elapsed: float) -> float:
    """회차가 끝난 뒤 다음 회차까지 쉴 시간(초).

    평소 주기(base_interval)는 "회차 시작부터 다음 회차 시작까지"의 최소 간격이다.
    종전에는 회차가 끝난 뒤 주기를 통째로 쉬어서, 항목이 많아 한 회차가 4분쯤
    걸리면 실제 간격이 5분이 됐다 (2026-09-27 로그: 회차 머리글이 약 5분 간격).
    그 1분 동안 난 취소표를 다른 사람이 먼저 잡아 가면 감시가 아예 못 본다.
    이미 주기보다 오래 걸린 회차는 쉬지 않고 바로 다음 회차로 간다.

    속도 제한으로 주기를 늘린 동안(interval > base_interval)은 종전처럼 통째로 쉰다.
    백오프 주기(120/300초)가 한 회차 시간보다 짧아 차감하면 사실상 안 쉬게 되는데,
    백오프의 목적이 요청을 실제로 줄이는 것이기 때문이다.
    """
    if interval > base_interval:
        return float(interval)
    return max(0.0, interval - elapsed)

KAKAO_API_URL = "https://booking.kakao.com/api/product/public/ticket/tickets/availableDates"
KAKAO_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36",
    "Referer": "https://booking.kakao.com/",
}


# ── 상태 변화 기반 로그 ────────────────────────────────────────────────
# 자리 상황은 대부분의 회차에서 직전 회차와 똑같다. 같은 줄을 매 회차 다시 찍으면
# 로그가 수천 줄로 불어나 정작 변화가 묻히고, 항목·날짜가 많을수록 stdout 쓰기가
# 한 회차 시간을 갉아먹는다. 그래서 "정상 상태" 로그는 바뀐 줄만 남긴다.
#   - 최초 관측(프로세스 시작 후 그 항목/날짜를 처음 본 회차)은 항상 남긴다
#   - 이후에는 직전 상태와 다를 때만 남긴다 (자리 수 증감 포함)
#   - 바뀐 게 하나도 없는 회차는 회차 머리글까지 통째로 침묵한다
# 오류·경고·전환 알림은 이 규칙을 타지 않고 항상 그대로 출력한다.
# 알림(ntfy)·자동예약 판단은 이 규칙과 무관하다 — 출력만 줄인다.
#
# 완전히 조용해지면 감시가 도는지 멈췄는지 구분이 안 되므로 두 단계로 살아 있음을 알린다.
#   LOG_TICK_MIN      무변동이 이어질 때 이 간격마다 한 줄 (회차·남은 시간·무변동 건수)
#   LOG_HEARTBEAT_MIN 변화가 없어도 이 간격마다 상태 줄 전체를 다시 찍는다 (스냅샷)
LOG_DEDUP = os.environ.get("LOG_DEDUP", "1") != "0"
LOG_HEARTBEAT_MIN = _env_num("LOG_HEARTBEAT_MIN", 60.0, float)
LOG_TICK_MIN = _env_num("LOG_TICK_MIN", 10.0, float)

_log_state: dict[str, tuple[str, float]] = {}  # key → (마지막 출력 상태 서명, 출력 시각)
_log_skipped = 0                               # 이번 회차에 생략한 줄 수
_round_header: str | None = None               # 아직 안 찍은 회차 머리글
_round_printed = False                         # 이번 회차에 뭐라도 찍었는지
_last_tick_at = 0.0                            # 마지막으로 살아 있음을 알린 시각


def set_round_header(text: str) -> None:
    """회차 머리글을 예약해 둔다. 실제 출력은 이 회차에 남길 게 생겼을 때."""
    global _round_header, _round_printed
    _round_header, _round_printed = text, False


def flush_round_header() -> None:
    """예약된 머리글이 있으면 지금 찍는다 (다른 줄보다 먼저 나오도록)."""
    global _round_header, _round_printed, _last_tick_at
    _round_printed = True
    _last_tick_at = time.monotonic()
    if _round_header is not None:
        # 아래 print 래퍼를 거치면 무한 재귀가 되므로 먼저 비우고 원본으로 찍는다
        header, _round_header = _round_header, None
        builtins.print(header, flush=True)


def print(*args, **kwargs):     # noqa: A001 — 이 모듈 안의 print를 의도적으로 가린다
    """출력 직전에 회차 머리글을 먼저 내보낸다.

    머리글을 늦게 찍는 방식이라, 어느 줄이 먼저 나오든 그 앞에 머리글이 와야 한다.
    출력 지점이 수십 군데(상태 줄·경고·오류·자동예약·진단)라 호출부를 일일이
    고치는 대신 모듈의 print를 한 겹 감싼다. builtins.print를 호출 시점에
    찾으므로 테스트가 print를 바꿔치기해도 그대로 동작한다.
    """
    flush_round_header()
    builtins.print(*args, **kwargs)


def log_state(key: str, body: str, *, sig: str | None = None, now_str: str | None = None,
              stamp: bool = True) -> bool:
    """상태가 직전과 달라졌을 때만 로그를 남긴다. 실제로 출력했으면 True.

    key  : 상태 단위(항목 또는 항목:날짜). 같은 key끼리 직전 값과 비교한다.
    body : 타임스탬프를 뺀 본문. 본문이 곧 상태이므로 그대로 서명으로 쓴다.
    sig  : 본문에 '남은 시간'처럼 매 회차 변하는 값이 섞여 있을 때만 따로 넘긴다.
    stamp: False면 타임스탬프 없이 본문만 출력한다 (들여쓴 보조 로그용).
    """
    global _log_skipped
    signature = body if sig is None else sig
    now = time.monotonic()
    prev = _log_state.get(key)
    if LOG_DEDUP and prev is not None:
        prev_sig, prev_at = prev
        if prev_sig == signature and (now - prev_at) < LOG_HEARTBEAT_MIN * 60:
            _log_skipped += 1
            return False
    _log_state[key] = (signature, now)
    flush_round_header()
    if not stamp:
        print(body, flush=True)
        return True
    ts = now_str or datetime.now(timezone(timedelta(hours=9))).strftime("%H:%M:%S")
    print(f"[{ts}] {body}", flush=True)
    return True


def reset_log_state() -> None:
    """상태 기억을 지운다 (테스트에서 회차 간 독립성을 확보할 때 사용)."""
    global _log_skipped, _round_header, _round_printed, _last_tick_at
    _log_state.clear()
    _log_skipped = 0
    _round_header, _round_printed, _last_tick_at = None, False, 0.0
    _url_checked_at.clear()   # 예약창 재확인 주기도 같이 리셋


def log_round_summary() -> None:
    """이번 회차에 생략한 줄 수를 한 줄로 요약한다.

    아무것도 안 찍힌 회차에서는 이 줄도 찍지 않는다. 그 회차는 통째로 침묵한다.
    """
    if _round_printed and _log_skipped:
        print(f"  → 직전과 동일한 상태 {_log_skipped}줄 생략 "
              f"(변화 시 즉시 기록 / 최대 {LOG_HEARTBEAT_MIN:g}분 간격 재출력)", flush=True)


def log_round_tick(iteration: int, remaining_min: float) -> None:
    """무변동으로 조용히 지나간 회차에, 가끔 살아 있다는 한 줄만 남긴다."""
    global _round_header, _last_tick_at
    if _round_printed:
        return                                   # 이미 뭔가 찍힌 회차
    now = time.monotonic()
    if now - _last_tick_at >= LOG_TICK_MIN * 60:
        _last_tick_at = now
        print(f"--- [{iteration}회차] 남은 시간: {remaining_min:.1f}분 | "
              f"무변동 ({len(_log_state)}건 동일) ---", flush=True)
    _round_header = None


def fetch_remote_monitors() -> dict:
    """GitHub의 최신 monitors.json. 실패하면 예외."""
    # raw.githubusercontent.com은 CDN이 최대 5분까지 옛 내용을 줄 수 있어
        # 방금 추가한 항목이 한두 바퀴 늦게 반영된다. 토큰이 있으면 캐시 없는
        # contents API로 읽고, 없으면 쿼리로 CDN 캐시를 우회한다.
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    repo = os.environ.get("GITHUB_REPOSITORY", "DuckOnDesk/naver-booking-monitor")
    if token:
        try:
            resp = requests.get(
                f"https://api.github.com/repos/{repo}/contents/monitors.json?ref=main",
                timeout=10, headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github.raw+json",
                })
            resp.raise_for_status()
            return resp.json()
        except Exception:
            pass    # API 한도 초과 등 → 아래 raw로
    resp = requests.get(f"{GITHUB_RAW_URL}?t={int(time.time())}", timeout=10)
    resp.raise_for_status()
    return resp.json()


class NewItemWatcher:
    """회차 중간·대기 중에 monitors.json을 다시 읽어 새로 켜진 항목을 찾는다.

    known은 직전에 읽은 설정의 활성 항목 id. 끈 뒤 다시 켠 항목도 새 항목으로 본다.
    읽기 실패는 조용히 넘긴다 — 다음 회차 머리의 정식 읽기가 경고를 남긴다.
    """

    def __init__(self) -> None:
        self.known: set[str] = set()
        self._next_poll = 0.0

    @staticmethod
    def _active_ids(monitors: list) -> set[str]:
        return {m.get("id", m.get("name", "")) for m in monitors if m.get("enabled", True)}

    def reset(self, monitors: list) -> list:
        """회차 머리에서 호출. 새 항목이 앞에 오도록 정렬한 목록을 돌려준다."""
        ids = self._active_ids(monitors)
        fresh = ids - self.known if self.known else set()
        self.known = ids
        self._next_poll = time.monotonic() + NEW_ITEM_POLL_SEC
        if not fresh:
            return monitors
        return ([m for m in monitors if m.get("id", m.get("name", "")) in fresh]
                + [m for m in monitors if m.get("id", m.get("name", "")) not in fresh])

    def poll(self, force: bool = False) -> list:
        """주기가 됐으면 다시 읽어 새로 켜진 항목을 돌려준다 (없으면 빈 목록)."""
        now = time.monotonic()
        if not force and now < self._next_poll:
            return []
        self._next_poll = now + NEW_ITEM_POLL_SEC
        try:
            monitors = fetch_remote_monitors().get("monitors", [])
        except Exception:
            return []
        ids = self._active_ids(monitors)
        fresh = [m for m in monitors
                 if m.get("enabled", True) and m.get("id", m.get("name", "")) not in self.known]
        self.known |= ids
        return fresh

    def sleep(self, seconds: float, tick=None) -> bool:
        """seconds 동안 쉬되, 새 항목이 보이면 바로 깨어난다. 깨어났으면 True.

        tick은 1초마다 부르는 콜백. True를 돌려주면 바로 깨어난다 (예약창 열림 전환 등).
        """
        end = time.monotonic() + seconds
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(left, 1.0, max(0.1, self._next_poll - time.monotonic())))
            if tick is not None and tick():
                return True
            if time.monotonic() >= self._next_poll:
                fresh = self.poll()
                if fresh:
                    # 회차 머리에서 앞으로 당겨지도록 known에서 다시 뺀다
                    self.known -= self._active_ids(fresh)
                    names = ", ".join(m.get("name", "?") for m in fresh)
                    print(f"[{datetime.now(timezone(timedelta(hours=9))).strftime('%H:%M:%S')}] "
                          f"➕ 새 항목 감지: {names} — 바로 확인", flush=True)
                    return True


def load_monitors(from_github: bool = False) -> dict:
    cfg = None
    if from_github:
        try:
            cfg = fetch_remote_monitors()
        except Exception as exc:
            print(f"[경고] GitHub에서 monitors.json 읽기 실패, 로컬 파일 사용: {exc}", flush=True)
    if cfg is None:
        cfg = json.loads(MONITORS_FILE.read_text(encoding="utf-8"))
    # URL에 끼어 든 공백을 지운다 (parse_naver_url 참고). 파싱만 고치면 예약창 확인·
    # 자동예약이 공백 섞인 URL(%20)로 엉뚱한 페이지를 연다.
    for m in cfg.get("monitors", []) if isinstance(cfg, dict) else []:
        if isinstance(m, dict) and isinstance(m.get("url"), str):
            m["url"] = re.sub(r"\s+", "", m["url"])
    return cfg


def parse_naver_url(url: str) -> dict | None:
    # URL에 공백이 끼어 들어오는 경우가 있다 (2026-10-23 디웨더: "items /8131769" —
    # 붙여넣기). URL에는 원래 공백이 없으니 지우고 본다.
    m = re.search(r"/booking/(\d+)/bizes/(\d+)/items/(\d+)", re.sub(r"\s+", "", url or ""))
    if not m:
        return None
    return {"service_id": int(m.group(1)), "biz_id": m.group(2), "item_id": m.group(3)}


def parse_kakao_url(url: str) -> str | None:
    m = re.search(r"/ticket/(\d+)", url)
    return m.group(1) if m else None


def _exc_label(exc: BaseException) -> str:
    """예외를 로그 한 줄에 넣을 수 있는 짧은 문자열로. 메시지가 비면 타입만 남는다."""
    msg = str(exc).strip()
    return f"{type(exc).__name__}: {msg[:120]}" if msg else type(exc).__name__


def _gql_error_summary(errors) -> str:
    """GraphQL errors 배열에서 앞의 두 건의 message만 뽑는다."""
    parts = []
    for err in list(errors)[:2]:
        msg = err.get("message") if isinstance(err, dict) else err
        parts.append(str(msg)[:80])
    return "; ".join(parts) or "메시지 없음"


# 네이버가 속도 제한을 걸 때 응답 본문에 심는 표식. 소문자로 맞춰 부분 일치로 본다.
# 숫자(429)는 넣지 않는다 — 본문에 우연히 섞인 식별자까지 걸린다. 상태 코드는
# rate_limited_response가 따로 본다.
RATE_LIMIT_MARKERS = ("toomanyrequests", "too many requests", "rate limit", "ratelimit")
# 상태 코드만으로 속도 제한이 확실한 값 (403 = 반복 요청 차단으로 관측됨).
RATE_LIMIT_STATUS = (429, 403)


def looks_rate_limited(text: str) -> bool:
    """이 문구가 속도 제한을 말하고 있는가.

    네이버는 속도 제한을 HTTP 429가 아니라 200 응답 본문의 errors[]에 담아 보낸다
    (BookingAPITooManyRequests). 상태 코드만 보던 종전 판정으로는 이게 잡히지 않아,
    차단당한 채로 자동 백오프가 발동하지 않고 같은 주기로 계속 두드렸다
    (2026-09-08 11:34~13:20 KST, 약 2시간 동안 전 항목 감시 공백).
    """
    low = (text or "").lower()
    return any(m in low for m in RATE_LIMIT_MARKERS)


_rate_limit_lock = threading.Lock()


def note_rate_limit(reason: str = "") -> None:
    """속도 제한 1건을 센다. 회차 끝의 주기 자동 조정이 이 값을 본다.

    날짜별 조회·운영 기간 재확인이 여러 스레드에서 돌므로 락을 건다.
    """
    global _rate_limit_hits, _naver_rate_limit_total
    with _rate_limit_lock:
        _rate_limit_hits += 1
        _naver_rate_limit_total += 1


def resp_error_hint(resp) -> str:
    """응답 본문에서 사유를 짧게 뽑는다. 못 뽑으면 빈 문자열.

    HTTP 400을 무조건 "필드 미지원"으로 단정하던 자리에 쓴다. 실제로는 속도 제한도
    400으로 오는데, 단정해 버리면 로그가 원인을 가린다 (위 2026-09-08 사례에서
    모든 항목이 동시에 "필드 미지원 추정"으로 찍혔다).
    """
    try:
        data = resp.json()
    except Exception:
        return ((resp.text or "").strip())[:80]
    if isinstance(data, dict) and data.get("errors"):
        return _gql_error_summary(data["errors"])
    if isinstance(data, dict):
        for k in ("message", "error", "errorMessage", "code"):
            if data.get(k):
                return str(data[k])[:80]
    return ""


def rate_limited_response(resp) -> str | None:
    """응답이 속도 제한이면 그 사유 문구를, 아니면 None. 잡히면 카운터도 올린다.

    상태 코드(429/403)와 본문 표식을 모두 본다 — 네이버는 둘 다 쓴다.
    """
    status = getattr(resp, "status_code", None)
    hint = resp_error_hint(resp)
    if status in RATE_LIMIT_STATUS or looks_rate_limited(hint):
        note_rate_limit(hint)
        return hint or f"HTTP {status}"
    return None


def summary_from_date_map(date_map) -> list[dict]:
    """daily.summary가 빈 상품용 — 같은 응답의 daily.date(날짜별 맵)로 요약을 만든다.

    2026-10-08 스포티파이: summary는 빈 목록인데 daily.date에는 판매일 2개가
    재고 560 / 예약 560(매진)으로 들어 있었다. 이 상품은 회차마다 정원 280과 별도로
    하루 정원 560이 걸려 있어서, 하루 정원이 차면 회차 재고(280/27 등)가 남아 보여도
    예약 페이지는 그날을 통째로 마감으로 그린다. 요약이 없으니 감시는 회차 합계로
    요약을 대신 만들었고(synth_day_summary), 매진인 날을 자리 많음으로 보고 있었다.

    요약이 채워지는 상품에서 맞춰 보면 summary = daily.date 중 isSaleDay이고
    stock>0인 날이며 숫자도 같다 (넷플 잔치: date의 판매일 90개 중 재고 0인 88개를
    빼면 요약 2개와 일치). 같은 규칙으로 만든다. 재고 0인 판매일까지 넣으면 회차로만
    재고를 관리하는 날이 매진으로 잡히므로 뺀다 — 그런 날은 종전처럼 슬롯으로 본다."""
    if not isinstance(date_map, dict):
        return []
    out = []
    for key, day in sorted(date_map.items()):
        if not isinstance(day, dict) or not day.get("isSaleDay"):
            continue
        stock = day.get("stock") or 0
        if stock <= 0:
            continue
        booked = day.get("bookingCount") or 0
        out.append({
            "dateKey": day.get("date") or key,
            "stock": stock,
            "bookingCount": booked,
            "hasBookableSlots": stock > booked,
            "isSaleDay": True,
        })
    return out


def check_availability(biz_id: str, item_id: str, service_id: int, target_dates: list) -> dict | None:
    today = datetime.now(timezone(timedelta(hours=9)))
    schedule_params = {
        "businessId": biz_id,
        "bizItemId": item_id,
        "businessTypeId": service_id,
        "startDateTime": today.strftime("%Y-%m-%dT00:00:00+09:00"),
        "endDateTime": (today + timedelta(days=90)).strftime("%Y-%m-%dT23:59:59+09:00"),
    }

    def _post(query: str) -> requests.Response:
        return requests.post(
            GRAPHQL_URL,
            json={"operationName": "schedule", "variables": {"scheduleParams": schedule_params}, "query": query},
            headers=HEADERS,
            timeout=15,
        )

    enhanced_query = (
        "query schedule($scheduleParams: ScheduleParams) {"
        "  schedule(input: $scheduleParams) {"
        "    bizItemSchedule { saleStartDate saleEndDate daily { date summary {"
        "      dateKey stock bookingCount hasBookableSlots isSaleDay __typename"
        "    } __typename } __typename } __typename } }"
    )
    base_query = (
        "query schedule($scheduleParams: ScheduleParams) {"
        "  schedule(input: $scheduleParams) {"
        "    bizItemSchedule { daily { date summary {"
        "      dateKey stock bookingCount hasBookableSlots isSaleDay __typename"
        "    } __typename } __typename } __typename } }"
    )

    # 실패 원인을 시도별로 모아 둔다. 예전에는 예외를 통째로 삼키고 "요청 실패" 한 줄만
    # 남겨서, 타임아웃인지 GraphQL 오류인지 차단인지 사후에 구분할 수 없었다
    # (2026-08-31 오전 하겐다즈·귤메달 연속 실패를 로그만으로는 진단 불가).
    fail_reasons: list[str] = []

    for i, (query, has_window) in enumerate([(enhanced_query, True), (base_query, False)]):
        label = "enhanced" if has_window else "base"
        try:
            resp = _post(query)
            resp.raise_for_status()
            data = resp.json()
            if data.get("errors"):
                # 아래 sched["daily"]["summary"]와 이름이 겹치지 않게 err_msg를 쓴다.
                err_msg = _gql_error_summary(data["errors"])
                if looks_rate_limited(err_msg):
                    # 속도 제한이면 다른 쿼리로 재시도하지 않는다. 막혀 있는데
                    # 한 번 더 두드려 봐야 차단만 길어진다.
                    note_rate_limit(err_msg)
                    fail_reasons.append(f"{label}: 속도 제한 ({err_msg})")
                    break
                fail_reasons.append(f"{label}: GraphQL errors ({err_msg})")
                continue
            sched = data["data"]["schedule"]["bizItemSchedule"]
            summary = sched["daily"]["summary"] or summary_from_date_map(sched["daily"].get("date"))
            days = (
                [d for d in summary if d["dateKey"] in target_dates]
                if target_dates
                else [d for d in summary if d["isSaleDay"]]
            )
            return {
                "days": days,
                "sale_start_date": sched.get("saleStartDate") if has_window else None,
                "sale_end_date": sched.get("saleEndDate") if has_window else None,
                "_all_summary": summary,
            }
        except requests.HTTPError as e:
            status = e.response.status_code
            # 상태 코드만으로 원인을 단정하지 않는다. 속도 제한은 429뿐 아니라
            # 400 본문으로도 오는데, 종전에는 400을 무조건 "필드 미지원"으로 적어
            # 로그가 진짜 원인을 가렸다 (resp_error_hint 참고).
            limited = rate_limited_response(e.response)
            if limited:
                fail_reasons.append(f"{label}: HTTP {status} 속도 제한 ({limited})")
                break
            if status == 400 and i == 0:
                # enhanced_query의 saleStartDate/saleEndDate가 이 서비스 타입에서
                # 미지원일 때 나는 400 → base_query로 재시도
                hint = resp_error_hint(e.response)
                fail_reasons.append(
                    f"{label}: HTTP 400 ({hint})" if hint else f"{label}: HTTP 400 (필드 미지원 추정)")
                continue
            print(f"  [오류] schedule API HTTP {status}", flush=True)
            fail_reasons.append(f"{label}: HTTP {status}")
            continue
        except Exception as exc:
            fail_reasons.append(f"{label}: {_exc_label(exc)}")
            continue

    print(f"  [오류] schedule API 요청 실패 — {' / '.join(fail_reasons) or '원인 불명'}", flush=True)
    return None


def slots_failed() -> dict:
    """fetch_slots의 조회 실패 반환값. 호출자가 dict를 확장하므로 매번 새로 만든다."""
    return {"times": [], "total": 0, "queried": False, "all_slots": [], "api_slot_count": 0}


def fetch_slots(biz_id: str, item_id: str, service_id: int, target_date: str) -> dict:
    """
    hourlySchedule API로 시간대별 슬롯 조회. 이미 지난 시간대·영업시간 밖은 제외.
      times   : 예약 가능한 미래 시간대 목록 (HH:MM)
      total   : 미래 슬롯 수 (지난 슬롯 제외, 가용 여부 무관)
      queried : API 호출 성공 여부
    """
    KST = timezone(timedelta(hours=9))
    now_kst = datetime.now(KST)

    # 네이버는 하루 24시간을 예약 단위(보통 30분)로 전부 내려준다. 영업시간 밖 슬롯도
    # isUnitSaleDay=true에 재고까지 채워서 오기 때문에, 이것만 보면 새벽 3시가 "자리
    # 있음"으로 잡힌다 (트루스 오브 뷰티: 실제 페이지는 11:00~18:30 16개인데 48개가 옴).
    # 실제 예약 페이지가 화면에서 빼는 기준이 isUnitBusinessDay이므로 같이 조회한다.
    # 이 필드를 지원하지 않는 스키마에 대비해, 실패하면 종전 필드만으로 재시도한다.
    def _query(fields: str) -> str:
        return (
            "query hourlySchedule($scheduleParams: ScheduleParams) {"
            "  schedule(input: $scheduleParams) {"
            "    bizItemSchedule {"
            f"      hourly {{ {fields} __typename }} __typename"
            "    } __typename"
            "  }"
            "}"
        )

    base_fields = "unitStartTime unitBookingCount unitStock isUnitSaleDay"
    queries = [_query(base_fields + " isUnitBusinessDay"), _query(base_fields)]

    try:
        data = None
        for i, query in enumerate(queries):
            resp = requests.post(
                "https://m.booking.naver.com/graphql?opName=hourlySchedule",
                json={
                    "operationName": "hourlySchedule",
                    "variables": {
                        "scheduleParams": {
                            "businessId": biz_id,
                            "businessTypeId": service_id,
                            "bizItemId": item_id,
                            "startDateTime": f"{target_date}T00:00:00+09:00",
                            "endDateTime": f"{target_date}T00:00:00+09:00",
                        }
                    },
                    "query": query,
                },
                headers=HEADERS,
                timeout=15,
            )
            if resp.status_code == 400 and i == 0:
                limited = rate_limited_response(resp)
                if limited:
                    print(f"  [오류] hourlySchedule 속도 제한 ({limited})", flush=True)
                    return slots_failed()
                continue          # isUnitBusinessDay 미지원 스키마 → 종전 쿼리로
            resp.raise_for_status()
            data = resp.json()
            if data.get("errors"):
                err_msg = _gql_error_summary(data["errors"])
                if looks_rate_limited(err_msg):
                    note_rate_limit(err_msg)
                    print(f"  [오류] hourlySchedule 속도 제한 ({err_msg})", flush=True)
                    return slots_failed()
                if i == 0:
                    data = None
                    continue
                return slots_failed()
            break
        if data is None:
            return slots_failed()

        hourly = data["data"]["schedule"]["bizItemSchedule"].get("hourly") or []

        future_slots = []
        for slot in hourly:
            if not slot.get("isUnitSaleDay"):
                continue
            # 필드를 안 내려주는 상품(None)은 종전대로 통과시킨다 — false일 때만 제외
            if slot.get("isUnitBusinessDay") is False:
                continue
            t_str = slot.get("unitStartTime")
            if t_str:
                try:
                    slot_dt = datetime.strptime(t_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
                    if slot_dt <= now_kst:
                        continue
                except ValueError:
                    pass
            future_slots.append(slot)

        available_times = [
            s["unitStartTime"][11:16]
            for s in future_slots
            if s.get("unitStock", 0) - s.get("unitBookingCount", 0) > 0
        ]

        # api_slot_count: 걸러내기 전 API가 내려준 시간대 개수.
        # "시간대가 원래 없는 상품"과 "시간대는 있는데 지금 살 게 없는 날"을 구분하는 데 쓴다.
        return {"times": available_times, "total": len(future_slots), "queried": True,
                "all_slots": future_slots, "api_slot_count": len(hourly)}

    except requests.HTTPError as e:
        limited = rate_limited_response(e.response)
        print(f"  [오류] hourlySchedule API HTTP {e.response.status_code}"
              + (f" — 속도 제한 ({limited})" if limited else ""), flush=True)
        return slots_failed()
    except Exception:
        return slots_failed()


# ── 날짜별 슬롯 동시 조회 ─────────────────────────────────────────────
# 날짜 하나 조회에 0.7초쯤 걸리는데 종전에는 한 날짜씩 차례로 불렀다. 날짜가 많은
# 항목(딥티크 등)은 그것만 10초가 넘었고, 월별 API가 비어 30일을 훑는 항목은 20초씩
# 걸렸다 (2026-10-02 로그). 한 항목의 날짜들을 미리 동시에 받아 두고, 아래 판정
# 루프는 받아 둔 결과를 꺼내 쓴다 — 판정 로직은 그대로, 요청 수도 그대로다.
# 동시 요청 수. 너무 올리면 네이버 속도 제한(429)에 걸린다. 1이면 종전처럼 차례로.
SLOT_FETCH_WORKERS = _env_num("SLOT_FETCH_WORKERS", 4)
_slot_cache: dict[tuple[str, str], dict] = {}   # (item_id, datekey) → fetch_slots 결과


def fetch_slots_many(parsed: dict, datekeys: list[str]) -> dict[str, dict]:
    """여러 날짜의 fetch_slots를 동시에 부른다. {datekey: 결과}."""
    keys = list(dict.fromkeys(datekeys))

    def one(dk: str) -> dict:
        try:
            return fetch_slots(parsed["biz_id"], parsed["item_id"], parsed["service_id"], dk)
        except Exception:
            return slots_failed()

    if SLOT_FETCH_WORKERS <= 1 or len(keys) < 2:
        return {dk: one(dk) for dk in keys}
    with ThreadPoolExecutor(max_workers=min(SLOT_FETCH_WORKERS, len(keys))) as ex:
        return dict(zip(keys, ex.map(one, keys)))


def prefetch_slots(parsed: dict, datekeys: list[str]) -> None:
    """이 항목에서 곧 볼 날짜들을 미리 동시에 받아 둔다 (get_slots가 꺼내 쓴다)."""
    _slot_cache.clear()
    for dk, si in fetch_slots_many(parsed, datekeys).items():
        _slot_cache[(parsed["item_id"], dk)] = si


def get_slots(parsed: dict, datekey: str) -> dict:
    """받아 둔 결과가 있으면 그걸(한 번만), 없으면 지금 조회한다."""
    si = _slot_cache.pop((parsed["item_id"], datekey), None)
    if si is not None:
        return si
    return fetch_slots(parsed["biz_id"], parsed["item_id"], parsed["service_id"], datekey)


# 시간대(hourly) 슬롯이 없는 일 단위 상품에서 "하루 전체"를 가리키는 슬롯 이름.
# unitStartTime[11:16] 슬라이스가 그대로 이 값이 되도록 슬롯을 만들어,
# 시간대 상품과 같은 코드 경로로 잔여 좌석·알림·상태 저장이 돌게 한다.
DAY_UNIT_TIME = "종일"


def day_has_stock(day: dict | None) -> bool:
    """일별 요약(daily summary) 기준으로 아직 살 자리가 남아 있는 판매일인지."""
    if not day or not day.get("isSaleDay"):
        return False
    return (day.get("stock") or 0) - (day.get("bookingCount") or 0) > 0


def fetch_day_slots(parsed: dict, datekey: str, day: dict | None,
                    prefetched: dict | None = None) -> dict:
    """해당 날짜의 시간대 슬롯 조회 (fetch_slots + 일 단위 상품 보정).

    prefetched: 호출자가 이미 같은 날짜로 fetch_slots를 부른 결과. 요약이 없는 날은
    경로를 고르기 전에 슬롯을 먼저 봐야 하는데(synth_day_summary 참고), 여기서 또
    부르면 같은 회차에 같은 요청이 두 번 나간다.

    시간대(hourly)를 아예 안 쓰고 일별 재고만 파는 상품이 있다. 그런 상품은 시간대가
    없다는 이유로 흘려보내면 자리가 나도 알림이 안 가므로, 하루 전체를 슬롯 하나로
    만들어 준다.

    단, "API가 시간대를 하나도 안 준 상품"일 때만 그렇게 한다. 시간대가 있는데
    지금 살 수 있는 게 없어서 목록이 비는 날(영업시간 밖만 남음·판매일 아님 등)까지
    일 단위로 보면, 일별 재고를 통째로 "자리 있음"으로 오해한다. 실제로 트루스
    오브 뷰티가 매진인데 "[종일] 521자리" 알림이 나갔다. 이 상품의 일별 재고는
    영업시간 밖 유령 슬롯까지 더한 값이라 실제 정원보다 훨씬 크다.
    """
    info = prefetched if prefetched is not None else get_slots(parsed, datekey)
    if info["queried"] and info.get("api_slot_count") == 0 and day_has_stock(day):
        stock = day.get("stock") or 0
        booked = day.get("bookingCount") or 0
        return {
            "times": [DAY_UNIT_TIME],
            "total": 1,
            "queried": True,
            "day_unit": True,
            "api_slot_count": 0,
            "all_slots": [{
                "unitStartTime": f"{datekey} {DAY_UNIT_TIME}",
                "unitStock": stock,
                "unitBookingCount": booked,
                "isUnitSaleDay": True,
            }],
        }
    return info


def synth_day_summary(datekey: str, slot_info: dict) -> dict | None:
    """일별 요약(daily summary)이 없는 날짜를 시간대(hourly) 합계로 대신 만든다.

    schedule API의 daily.summary에 판매일을 한 줄도 안 내려주는 상품이 있다
    (클리오 팝업, businessTypeId 6 — 90일치 요약이 통째로 비어서 매 회차 "전체 날짜
    스캔"으로 날짜를 찾아냈다). 감시 루프는 이 요약이 있어야 예약 가능 경로로
    들어가므로, hourlySchedule이 "재고 14 / 예약 0"이라고 답하는 날짜까지 매 회차
    "예약불가 (재고:14 / 예약:0)"로만 적히고 알림이 한 번도 나가지 않았다.
    실제 예약 페이지에서는 그 시간대가 멀쩡히 잡히는 상태였다.

    hourlySchedule은 같은 상품에서도 정상 응답한다. 그래서 요약이 없는 날은 슬롯
    합계로 같은 모양의 요약을 만들어 준다 — 자리 판정은 어차피 슬롯 기준이고
    (daily_note 참고), 요약은 경로를 여는 열쇠 역할만 한다.

    슬롯이 하나도 없으면 None. "자리가 없다"가 아니라 "이 날짜는 볼 게 없다"는
    뜻이므로 종전 매진 경로로 그대로 흘려보낸다.
    """
    slots = slot_info.get("all_slots") or []
    if not slot_info.get("queried") or not slots:
        return None
    stock, booking = slot_totals(slots)
    return {
        "dateKey": datekey,
        "stock": stock,
        "bookingCount": booking,
        "hasBookableSlots": stock > booking,
        "isSaleDay": True,
        "_synthetic": True,
    }


def fetch_calendar_day_status(service_id: int, biz_id: str, datekey: str) -> bool | None:
    """네이버 예약 캘린더(월별) API로 특정 날짜의 실제 마감 여부를 재확인.

    hourlySchedule/schedule GraphQL의 재고·예약수는 인기 상품에서 몇 분~몇십 분씩
    캐시가 지연돼, 실제로는 매진된 날짜인데도 자리 있음으로 보일 때가 있다(실제
    예약 페이지 캘린더에는 "마감"으로 뜨는데 우리 쪽은 계속 재고>0으로 판단하는
    사례 확인됨). 캘린더 API는 페이지가 실제로 쓰는 값을 그대로 반환하므로, 알림
    발송 직전 교차 확인용으로만 쓴다.
    True=예약 가능 확인, False=마감 확인, None=조회 실패/판단 불가(알림 보류하지 않음).

    2026-09-08 현재 꺼 둔다 (CALENDAR_CROSSCHECK). 아래 URL이 JSON이 아니라 HTML
    페이지를 돌려주게 바뀌어서, 이 함수는 예외를 삼키고 늘 None을 반환한다. 즉 걸러
    내는 건 하나도 없으면서 알림 직전에 요청 한 번(최대 10초)을 더 쓴다 — 취소표가
    막 났을 때라 가장 급한 순간이다. 오알림이 잦지 않아 되살리는 건 미뤄 두었고,
    올바른 엔드포인트를 찾으면(예약 페이지에서 날짜를 고른 상태로 네트워크를 캡처하면
    나온다) 아래 코드는 그대로 두고 플래그만 켜면 된다.
    """
    if not CALENDAR_CROSSCHECK:
        return None
    ym = datekey[:7]
    try:
        resp = requests.get(
            f"https://m.booking.naver.com/booking/{service_id}/bizes/{biz_id}/calendars/{ym}",
            headers=HEADERS, timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
    except requests.HTTPError as e:
        rate_limited_response(e.response)   # 알림 직전 교차확인도 속도 제한에 걸린다
        return None
    except Exception:
        return None

    calendars = data.get("calendars") or data.get("data")
    day = None
    if isinstance(calendars, list):
        day = next((d for d in calendars if d.get("date") == datekey or d.get("dateKey") == datekey), None)
    elif isinstance(calendars, dict):
        day = calendars.get(datekey)
    if not isinstance(day, dict):
        return None

    if day.get("available") or day.get("bookable"):
        return True
    status = (day.get("status") or "").upper()
    if status in ("AVAILABLE", "A"):
        return True
    if status:
        return False
    return None


def _log_alert_diagnostics(name: str, date_str: str, day_summary: dict | None,
                           slot_info: dict, ref_slots: list, cal_status: bool | None,
                           ba_code: str, ba_value: int, tag: str) -> None:
    """알림 발송을 판단하는 시점의 API 원본 값을 로그로 남긴다 (동작에는 영향 없음).

    실제 예약 페이지는 "마감"인데 우리 쪽은 자리 있음으로 판단해 알림이 나가는 사례가
    있었다(뷰오리: 재고 30 / 예약 0인 채로 상품이 내려갔는데도 hasBookableSlots=true).
    그런 일이 또 생겼을 때 어떤 필드가 실제 화면과 어긋났는지 로그만 보고 판단할 수
    있도록, 판단 근거가 된 값을 원본 그대로 남긴다.
    """
    d = day_summary or {}
    slots = ", ".join(
        f"{(s.get('unitStartTime') or '?')[11:16]}"
        f"(saleDay={s.get('isUnitSaleDay')},bizDay={s.get('isUnitBusinessDay')},"
        f"stock={s.get('unitStock')},booked={s.get('unitBookingCount')})"
        for s in (ref_slots or [])
    ) or "없음"
    print(f"  [진단:{tag}] {name} {date_str}", flush=True)
    synth = " (일별 요약 없음 → 시간대 합계로 대신 만든 값)" if d.get("_synthetic") else ""
    print(f"  [진단:{tag}]   daily  = hasBookableSlots={d.get('hasBookableSlots')} "
          f"isSaleDay={d.get('isSaleDay')} stock={d.get('stock')} "
          f"bookingCount={d.get('bookingCount')}{synth}", flush=True)
    print(f"  [진단:{tag}]   hourly = {slots}", flush=True)
    cal_label = (f"{cal_status}(True=가능/False=마감/None=판단불가)"
                 if CALENDAR_CROSSCHECK else "꺼짐(CALENDAR_CROSSCHECK=0)")
    print(f"  [진단:{tag}]   기타   = calendarAPI={cal_label} "
          f"queried={slot_info.get('queried')} total={slot_info.get('total')} "
          f"예약제한={ba_code}/{ba_value}{restriction_unit(ba_code)}", flush=True)


def fetch_item_restrictions(biz_id: str) -> dict:
    """업체(business) API에서 예약 가능 제한 코드·값을 조회.
    네이버 예약 업체 설정의 bookingAvailableCode / bookingAvailableValue 필드를 읽는다.
      RI01 → 제한 없음 (실시간 예약)
      RI02 → 일(day) 단위 사전 마감 (value=1 이면 당일예약 불가)
      RI03 → 시간(hour) 단위 사전 마감 (value=3 이면 시작 3시간 전에 예약이 닫힌다)
    조회 실패 시 빈 dict 반환 — 호출부는 이걸 "제한 없음"으로 바꾸지 말고 직전
    값을 그대로 들고 가야 한다 (RESTRICTION_KEYS / _merge_probed_period 참고).

    RI03은 2026-09-08 하겐다즈에서 확인했다. 예약 페이지가 부르는 같은 business
    쿼리가 RI03/3을 돌려주고, 그 시각 기준 3시간 안에 시작하는 회차는 시간 선택창에
    버튼이 아예 그려지지 않았다. 슬롯(hourly) 응답에는 그 신호가 없다 — 후보 필드를
    하나씩 던져 본 결과 isUnitSaleDay/isUnitBusinessDay 말고는 아무것도 없었고,
    막힌 회차도 둘 다 true로 왔다."""
    query = (
        "query business($businessId: String) {"
        "  business(input: { businessId: $businessId }) {"
        "    bookingAvailableCode bookingAvailableValue __typename"
        "  }"
        "}"
    )
    # GitHub Actions(미국)에서는 이 요청이 자주 시간 초과로 떨어진다 (2026-10-01~02
    # 로그: 조회 약 165건 중 131건 실패). 짧은 타임아웃으로 몇 번 다시 시도한다.
    for attempt in range(RESTRICTION_FETCH_TRIES):
        got = _fetch_item_restrictions_once(biz_id, query)
        if got:
            return got
        if attempt + 1 < RESTRICTION_FETCH_TRIES:
            time.sleep(1)
    return {}


RESTRICTION_FETCH_TRIES = _env_num("RESTRICTION_FETCH_TRIES", 3)

# 예약 페이지가 부르는 bizItems 쿼리. 계정당 예약 인원 한도는 상품 설정의
# bookingCountSettingJson.maxPersonBookingCount 에 있다 (2026-10-16 어바웃톤 진단 로그:
# {"maxPersonBookingCount": 1} — 화면에서도 1명까지만 됐다).
BIZ_ITEMS_COUNT_QUERY = (
    "query bizItems($input: BizItemsParams) {"
    "  bizItems(input: $input) { bizItemId bookingCountSettingJson __typename } }"
)


def fetch_max_person_count(biz_id: str, item_id: str) -> int | None:
    """계정당 예약 가능 인원. 0 = 제한 없음, None = 조회 실패(모름).

    조회 실패를 0으로 바꾸면 웹앱에 "제한 없음"이 거짓으로 뜬다 — 실패는 직전 값을
    살린다 (_merge_restriction 참고)."""
    body = {
        "operationName": "bizItems",
        "variables": {"input": {"businessId": str(biz_id), "lang": "ko",
                                "projections": "RESOURCE"}},
        "query": BIZ_ITEMS_COUNT_QUERY,
    }
    for attempt in range(RESTRICTION_FETCH_TRIES):
        try:
            resp = requests.post("https://m.booking.naver.com/graphql?opName=bizItems",
                                 json=body, headers=HEADERS, timeout=8)
            resp.raise_for_status()
            data = resp.json()
            if data.get("errors"):
                err_msg = _gql_error_summary(data["errors"])
                if looks_rate_limited(err_msg):
                    note_rate_limit(err_msg)
            else:
                items = (data.get("data") or {}).get("bizItems") or []
                it = next((i for i in items if str(i.get("bizItemId")) == str(item_id)), None)
                if it is None:
                    return None
                setting = it.get("bookingCountSettingJson") or {}
                try:
                    return max(int(setting.get("maxPersonBookingCount") or 0), 0)
                except (TypeError, ValueError):
                    return 0
        except requests.HTTPError as e:
            rate_limited_response(e.response)
        except Exception:
            pass
        if attempt + 1 < RESTRICTION_FETCH_TRIES:
            time.sleep(1)
    return None


def _fetch_item_restrictions_once(biz_id: str, query: str) -> dict:
    try:
        resp = requests.post(
            "https://m.booking.naver.com/graphql?opName=business",
            json={"operationName": "business", "variables": {"businessId": biz_id}, "query": query},
            headers=HEADERS,
            timeout=8,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("errors"):
            err_msg = _gql_error_summary(data["errors"])
            if looks_rate_limited(err_msg):
                note_rate_limit(err_msg)
            return {}
        biz = data["data"]["business"]
        return {
            "booking_available_code":  biz.get("bookingAvailableCode") or "RI01",
            "booking_available_value": int(biz.get("bookingAvailableValue") or 0),
        }
    except requests.HTTPError as e:
        rate_limited_response(e.response)
        return {}
    except Exception:
        return {}


def check_kakao_dates(ticket_id: str, target_dates: list, kakao_cookies: str) -> list | None:
    today = datetime.now(timezone(timedelta(hours=9)))
    today_str = today.strftime("%Y-%m-%d")
    end_str = (today + timedelta(days=120)).strftime("%Y-%m-%d")
    headers = {**KAKAO_HEADERS}
    if kakao_cookies:
        headers["Cookie"] = kakao_cookies
    target_set = set(target_dates)
    try:
        resp = requests.get(
            KAKAO_API_URL,
            params={"ticketId": ticket_id, "preview": "false", "startDate": today_str, "endDate": end_str},
            headers=headers,
            timeout=15,
        )
        resp.raise_for_status()
        return [
            d for d in resp.json()
            if d["date"] >= today_str
            and (not target_set or d["date"] in target_set)
        ]
    except requests.HTTPError as e:
        print(f"  [오류] 카카오 API HTTP {e.response.status_code}", flush=True)
        if e.response.status_code in (429, 403):
            global _rate_limit_hits
            _rate_limit_hits += 1
        return None
    except Exception as e:
        print(f"  [오류] 카카오 API 실패: {e}", flush=True)
        return None


def _parse_dt(dt_str: str | None) -> datetime | None:
    if not dt_str:
        return None
    try:
        dt = datetime.fromisoformat(dt_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone(timedelta(hours=9)))
        return dt
    except ValueError:
        return None


def _cache_entry_stale(cache_entry: dict, now_kst: datetime) -> bool:
    """schedule_cache 항목이 TTL을 넘겨 재탐색이 필요한지 여부.

    업체가 운영 기간을 도중에 바꾸면 캐시가 옛 기간을 물고 있게 되고,
    늘어난 날짜는 탐색 범위 제한에 걸려 아예 조회되지 않는다.
    checked_at이 TTL보다 오래된 항목은 루프 도중에도 다시 조회한다.
    """
    if SCHEDULE_CACHE_TTL_MIN <= 0:
        return False
    checked_at = _parse_dt(cache_entry.get("checked_at"))
    if checked_at is None:
        return True
    # 운영 기간을 못 찾은 항목은 회차마다 30일을 훑는 대신 재확인으로 기간을 찾는다.
    # 새로 열리는 날짜를 늦게 알지 않도록 이런 항목은 더 자주 재확인한다
    # (재확인은 백그라운드라 회차를 붙잡지 않는다).
    ttl = SCHEDULE_CACHE_TTL_MIN
    if not (cache_entry.get("available_start") or cache_entry.get("available_end")):
        ttl = min(ttl, NO_PERIOD_REPROBE_MIN)
    return (now_kst - checked_at) >= timedelta(minutes=ttl)


def load_reprobe_requests(from_github: bool = True) -> dict:
    """웹앱이 남긴 운영 기간 재탐색 요청 로드 → {cache_key: 요청 시각 문자열}.

    실행 중인 job은 로컬 파일만 보면 요청을 볼 수 없으므로 GitHub raw를 먼저 읽는다.
    파일이 없거나 읽기에 실패하면 빈 dict (요청 없음으로 간주).
    """
    data = None
    if from_github:
        try:
            resp = requests.get(f"{GITHUB_RAW_REPROBE_URL}?_={int(time.time())}", timeout=10)
            if resp.status_code == 200:
                data = resp.json()
        except Exception as exc:
            print(f"[경고] 재탐색 요청 읽기 실패(GitHub), 로컬 파일 사용: {exc}", flush=True)
    if data is None:
        try:
            if REPROBE_REQUEST_FILE.exists():
                data = json.loads(REPROBE_REQUEST_FILE.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[경고] 재탐색 요청 파일 읽기 실패: {exc}", flush=True)
    if not isinstance(data, dict):
        return {}
    reqs = data.get("requests")
    return reqs if isinstance(reqs, dict) else {}


def _reprobe_requested(cache_entry: dict, requested_at: str | None) -> bool:
    """재탐색 요청 시각이 캐시의 checked_at보다 나중인지 (= 아직 처리 안 된 요청)."""
    req_dt = _parse_dt(requested_at)
    if req_dt is None:
        return False
    checked_at = _parse_dt(cache_entry.get("checked_at"))
    return checked_at is None or req_dt > checked_at


# 캐시 항목에서 예약 제한을 나타내는 키.
RESTRICTION_KEYS = ("booking_available_code", "booking_available_value")

# 예약 마감 코드별 단위. RI01은 제한 없음이라 여기 없다.
RESTRICTION_UNIT = {"RI02": "일", "RI03": "시간"}


def restriction_unit(code: str) -> str:
    return RESTRICTION_UNIT.get(code, "")


def booking_cutoffs(code: str, value: int, now_kst: datetime) -> tuple:
    """(cutoff_date, cutoff_dt) — 이 경계보다 이른 건 예약이 안 된다.

    RI02는 날짜를 통째로 막고(cutoff_date 미만인 날), RI03은 회차 시작 시각을 막는다
    (cutoff_dt 이전에 시작하는 회차). 둘 중 하나만 채워진다.
    """
    if code == "RI02" and value > 0:
        return now_kst.date() + timedelta(days=value), None
    if code == "RI03" and value > 0:
        return None, now_kst + timedelta(hours=value)
    return None, None


def split_by_cutoff(per_slot: list, datekey: str, cutoff_dt) -> tuple[list, list]:
    """(예약 가능한 회차, 마감에 걸린 회차)로 가른다.

    RI03(시간 단위 마감)이 걸린 항목에서 쓴다. 종전에는 이 구분이 없어, 실제로는
    버튼조차 안 그려지는 회차를 "예약 가능"으로 알렸다 (2026-09-08 하겐다즈 09-08
    15:00 — 업체 설정이 RI03/3인데 13:34에 알림이 나갔다).

    시각을 못 읽는 회차([종일] 같은 일 단위 슬롯 포함)는 거르지 않는다. 근거 없이
    막으면 진짜 자리를 놓친다.
    """
    if cutoff_dt is None:
        return list(per_slot), []
    keep, blocked = [], []
    for t, c in per_slot:
        try:
            start = datetime.strptime(f"{datekey} {t}", "%Y-%m-%d %H:%M").replace(
                tzinfo=timezone(timedelta(hours=9)))
        except ValueError:
            keep.append((t, c))
            continue
        (keep if start >= cutoff_dt else blocked).append((t, c))
    return keep, blocked


def _merge_restriction(old: dict, new: dict) -> dict:
    """예약 제한 조회에 실패한 재탐색 결과에는 직전 값을 그대로 물려준다.

    종전에는 실패가 곧 RI01/0(제한 없음)이었다. 그래서 하겐다즈의 캐시가
    RI03/3 ↔ RI01/0을 오갔고(2026-09-08 08:08 RI01 / 11:13 RI03 / 12:27 RI01 —
    12:27은 속도 제한으로 감시가 비어 있던 구간이다), 하필 RI01로 떨어져 있을 때는
    마감된 회차도 예약 가능으로 보였다. 조회 실패는 "제한 없음"이 아니라 "모름"이다.
    """
    merged = dict(new)
    # 계정당 인원 한도도 같은 규칙이다 — None(조회 실패)이 직전 값을 지우지 않게.
    if merged.get("max_person_booking_count") is None \
            and old.get("max_person_booking_count") is not None:
        merged["max_person_booking_count"] = old["max_person_booking_count"]
    if new.get("restriction_ok"):
        return merged
    for k in RESTRICTION_KEYS:
        if old.get(k) is not None:
            merged[k] = old[k]
    return merged


def _merge_probed_period(old: dict, new: dict) -> dict:
    """재탐색 결과(new)를 기존 캐시(old)와 병합하되, 이미 시작된 운영 기간의
    available_start는 유지한다.

    schedule API는 startDateTime=오늘 기준으로만 날짜를 돌려주므로(check_availability),
    이미 시작된 팝업을 재탐색하면 과거 시작일은 API 응답 범위 밖이라 보이지 않고 '오늘'이
    새 시작일처럼 관측된다. 이 값을 그대로 받아들이면 실제로는 기간이 바뀌지 않았는데도
    available_start가 하루 지날 때마다 오늘 날짜로 계속 밀려나며 "운영 기간 변경"으로
    오탐된다. 기존 시작일이 이미 지났다면(오늘 >= 기존 시작일) 재탐색으로는 그 값을 다시
    확인할 방법이 없으므로 새로 관측된 값을 버리고 기존 값을 그대로 유지한다.

    마지막으로 확인된 종료일은 last_end에 남긴다. 팝업이 끝나면 available_end가 None이
    되는데, 매진 등으로 기간 도중에 잠깐 None이 되기도 해서 그것만으로는 종료를 알 수 없다
    (ended_period 참고).
    """
    last_end = new.get("available_end") or old.get("available_end") or old.get("last_end")
    if last_end:
        new = {**new, "last_end": last_end}
    old_start = old.get("available_start")
    if not old_start:
        return _merge_restriction(old, new)
    try:
        already_started = date.fromisoformat(old_start) <= datetime.now(timezone(timedelta(hours=9))).date()
    except ValueError:
        already_started = False
    if not already_started:
        return _merge_restriction(old, new)
    merged = _merge_restriction(old, dict(new))
    merged["available_start"] = old_start
    return merged


def _period_changed(old: dict, new: dict) -> bool:
    """운영 기간/예약 제한이 실제로 바뀌었는지 (checked_at 갱신만인 경우는 제외)."""
    keys = ("available_start", "available_end", "sale_start_date", "sale_end_date",
            "booking_available_code", "booking_available_value")
    return any(old.get(k) != new.get(k) for k in keys)


def _fmt_range(entry: dict, start_key: str, end_key: str) -> str:
    """캐시 항목의 기간을 'MM-DD~MM-DD' 형태로. 값이 없으면 '없음'."""
    s, e = entry.get(start_key), entry.get(end_key)
    if not s and not e:
        return "없음"
    return f"{(s or '?')[5:] if s else '?'}~{(e or '?')[5:] if e else '?'}"


def _describe_period_change(old: dict, new: dict) -> str:
    """운영 기간 변경 내용을 알림 본문용 문자열로. 바뀐 항목만 줄 단위로 나열."""
    lines = []

    if (old.get("available_start") != new.get("available_start")
            or old.get("available_end") != new.get("available_end")):
        before, after = _fmt_range(old, "available_start", "available_end"), _fmt_range(new, "available_start", "available_end")
        note = ""
        o_end, n_end = old.get("available_end"), new.get("available_end")
        if o_end and n_end:
            diff = (date.fromisoformat(n_end) - date.fromisoformat(o_end)).days
            if diff > 0:
                note = f" (종료일 {diff}일 연장)"
            elif diff < 0:
                note = f" (종료일 {-diff}일 단축)"
        lines.append(f"운영 기간: {before} → {after}{note}")

    if (old.get("sale_start_date") != new.get("sale_start_date")
            or old.get("sale_end_date") != new.get("sale_end_date")):
        lines.append(f"판매 기간: {_fmt_range(old, 'sale_start_date', 'sale_end_date')} → "
                     f"{_fmt_range(new, 'sale_start_date', 'sale_end_date')}")

    if (old.get("booking_available_code") != new.get("booking_available_code")
            or old.get("booking_available_value") != new.get("booking_available_value")):
        lines.append(f"예약 제한: {old.get('booking_available_code') or '없음'}/{old.get('booking_available_value') or 0}일 → "
                     f"{new.get('booking_available_code') or '없음'}/{new.get('booking_available_value') or 0}일")

    return "\n".join(lines)


def booking_window_status(item: dict, sale_start_date: str | None, sale_end_date: str | None) -> tuple[bool, str]:
    """(is_open, reason) 반환. is_open=True 이면 지금 예약 가능한 상태."""
    now = datetime.now(timezone(timedelta(hours=9)))

    manual_open = _parse_dt(item.get("booking_open_datetime"))
    manual_close = _parse_dt(item.get("booking_close_datetime"))

    if manual_open and now < manual_open:
        return False, f"예약 오픈 전 ({manual_open.strftime('%m/%d %H:%M')} 오픈)"
    if manual_close and now > manual_close:
        return False, f"예약 마감 ({manual_close.strftime('%m/%d %H:%M')} 종료)"

    api_start = _parse_dt(sale_start_date)
    api_end = _parse_dt(sale_end_date)

    if api_start and now < api_start:
        return False, f"예약 오픈 전 ({api_start.strftime('%m/%d %H:%M')} 오픈)"
    if api_end and now > api_end:
        return False, "예약 기간 종료"

    return True, ""


def _open_time_label(target: datetime | None) -> str:
    """오픈 예정 시각을 '오픈전-D일 H시 오픈' 형태로. target을 모르면 '오픈전'."""
    if not target:
        return "오픈전"
    time_part = target.strftime("%d일 %H시") if target.minute == 0 else target.strftime("%d일 %H시%M분")
    return f"오픈전-{time_part} 오픈"


def send_ntfy(topic: str, title: str, body: str, url: str) -> None:
    try:
        requests.post(
            f"https://ntfy.sh/{topic}",
            data=body.encode("utf-8"),
            headers={
                "Title": title.encode("utf-8"),
                "Priority": "urgent",
                "Click": url,
                "Tags": "bell",
            },
            timeout=10,
        )
        print("  → ntfy 전송 완료", flush=True)
    except Exception as exc:
        print(f"  [ntfy 오류] {exc}", flush=True)


def _format_slot_parts(per_slot: list[tuple[str, int]], prev_slots: dict | None) -> tuple[list[str], list[tuple[str, int]]]:
    """슬롯별 (시간, 잔여) 목록을 로그용 문자열로 변환.
    Returns (log_parts, increased) — increased는 이전 대비 증가한 (시간, 증가분) 목록.
    """
    increased = []
    if prev_slots is not None:
        for t, c in per_slot:
            d = c - prev_slots.get(t, 0)
            if d > 0:
                increased.append((t, d))
    inc_map = dict(increased)

    log_parts = []
    for t, c in per_slot:
        d = inc_map.get(t, 0)
        if d > 0:
            log_parts.append(f"[{t}] {c}자리(+{d})")
        else:
            log_parts.append(f"[{t}] {c}자리")
    return log_parts, increased


STOCK_KEY_SUFFIX = ":stock"
SCOPE_KEY_SUFFIX = ":scope"
# 재고 스냅샷을 기록한 시각("{item_id}:stock_at"). 날짜별이 아니라 항목 단위다.
# 화면(stock.html)이 "언제 받아 둔 재고인지"를 이 값으로 찍는다. 이게 없으면 화면은
# 페이지를 연 시각을 기준으로 적게 되는데, 그러면 모니터가 몇 시간째 멈춰 있어도
# 늘 방금 받은 값처럼 보인다.
STOCK_AT_SUFFIX = ":stock_at"

# 감시 날짜/시간(target_dates)을 바꾼 회차에 붙는 라벨. 업체가 자리를 내린 것과
# 우리가 감시 범위를 좁힌 것은 전혀 다른 사건인데, 스냅샷 비교만 보면 똑같이
# "시간대 사라짐"으로 보인다 (2026-09-09 마녀공장: 감시를 11:00-12:00으로 좁힌
# 직후 회차에 12:30~18:00 15개 시간대가 통째로 내려간 것처럼 알림이 나갔다).
SCOPE_CHANGE_LABEL = "감시 날짜/시간 변경"


def watch_scope(time_range: tuple | None) -> str:
    """감시 시간 범위를 스냅샷과 함께 저장할 문자열로. 하루 전체면 빈 문자열."""
    return f"{time_range[0]}-{time_range[1]}" if time_range else ""


def _scope_label(scope: str | None) -> str:
    return scope or "하루 전체"


def _scope_change_parts(prev: dict, cur: dict) -> list[str]:
    """감시 범위가 바뀐 회차의 본문 — 계속 감시 중인 시간대의 재고·잔여 증감만.

    감시에서 빠진 시간대는 적지 않는다. 그 숫자는 빠지기 직전 마지막으로 본 값
    그대로라 "재고 45/예약 45"처럼 변한 게 없어 보이는데, 목록에 늘어놓으면
    업체가 자리를 내린 것처럼 읽힌다.
    """
    parts = []
    for t in sorted(set(prev) & set(cur)):
        a, b = prev[t], cur[t]
        if a == b:
            continue
        seg = []
        if a[0] != b[0]:
            seg.append(f"재고 {a[0]}→{b[0]}")
        if a[0] - a[1] != b[0] - b[1]:
            seg.append(f"잔여 {a[0] - a[1]}→{b[0] - b[1]}")
        if seg:
            parts.append(f"{t} " + ", ".join(seg))
    return parts


def slot_stock_map(ref_slots: list) -> dict:
    """슬롯 목록 → {HH:MM: [재고, 예약]}. 재고 변경 감지용 스냅샷."""
    snap = {}
    for s in ref_slots or []:
        t = (s.get("unitStartTime") or "")[11:16]
        if t:
            snap[t] = [s.get("unitStock", 0), s.get("unitBookingCount", 0)]
    return snap


def _slot_delta(prev: dict, cur: dict, ignored: set) -> dict:
    """이력용 슬롯 변화 — {시간: {"from": [재고,예약]|None, "to": [재고,예약]|None}}.

    로그 문자열(parts)과 달리 그대로 다시 읽을 수 있어야 해서 따로 만든다.
    시간이 지나 빠진 슬롯(ignored)은 변화가 아니므로 넣지 않는다.
    """
    out = {}
    for t in sorted(set(prev) | set(cur)):
        if t in ignored:
            continue
        a, b = prev.get(t), cur.get(t)
        if a != b:
            out[t] = {"from": a, "to": b}
    return out


def _stock_change_label(removed: bool, added: bool, p_stock: int, c_stock: int) -> str:
    """업체가 자리를 어떻게 건드렸는지 한 마디로. 📦 알림 제목에 붙는다.

    "시간대 사라짐"은 그 회차가 목록에서 통째로 없어진 것이고(업체가 삭제했거나
    판매일·영업일에서 뺐다), "재고만 줄어듦"은 회차는 그대로 있고 자리 수만 깎인
    것이다. 종전 이름("시간대 내려감")은 숫자가 내려갔다는 뜻으로도 읽혀 둘이
    헷갈렸다. 매진은 어느 쪽도 아니다 — 슬롯이 남아 있으니 예약 쪽 변화다.
    """
    if removed:
        return "시간대 사라짐"
    if added:
        return "시간대 추가"
    if c_stock < p_stock:
        return "재고만 줄어듦"
    if c_stock > p_stock:
        return "재고만 늘어남"
    return "구성 변경"


def _booking_change_label(booked_delta: int) -> str:
    """예약이 들고 난 것을 한 마디로. 로그 전용 — 이쪽만 움직인 회차는 알리지 않는다.

    예약 증감은 양쪽 회차에 다 있는 시간대만 놓고 센다(booked_delta). 총합으로 세면
    예약이 걸린 시간대가 통째로 내려간 것까지 "예약 취소"로 읽힌다 — 자리가 사라진
    이유를 가리려고 만든 라벨이 정작 그 이유를 뒤집어 말하는 꼴이 된다.
    """
    if booked_delta > 0:
        return "예약 발생"
    if booked_delta < 0:
        return "예약 취소"
    return "예약 자리 이동"


# 📊 알림이 두 가지 사건을 한 이름("재고 변경")으로 불렀다. 재고는 업체가 열어 둔
# 자리 수고, 그게 그대로인데 예약이 들고 나면 변하는 건 예약 가능한 자리(잔여)다.
# 한 이름으로 알리면 "업체가 자리를 내렸다"와 "누가 예약을 잡았다"가 구별되지 않는다
# — 앞은 기다려도 안 돌아오고 뒤는 취소표로 돌아올 수 있으니 뜻이 정반대다.
# 이 분류는 로그 줄에 붙는 이름이다. 알림 제목은 여기서 갈라 쓴다 — 업체 쪽은
# 📦 재고 변동, 겹친 회차의 예약 쪽은 🎟️ 예약 발생으로 따로 나간다.
STOCK_MOVED  = ("📦", "재고 변동")            # 업체가 자리를 넣거나 뺐다
BOOKING_MOVED = ("🎟️", "예약 변동")           # 재고는 그대로, 예약이 들거나 빠졌다
BOTH_MOVED   = ("📊", "재고·예약 함께 변동")


def _change_kind(stock_moved: bool, booking_moved: bool) -> tuple[str, str]:
    """이번 변화가 업체 쪽인지 예약 쪽인지 (아이콘, 분류 이름)로."""
    if stock_moved and booking_moved:
        return BOTH_MOVED
    if stock_moved:
        return STOCK_MOVED
    if booking_moved:
        return BOOKING_MOVED
    return ("📊", "구성 변동")   # parts가 비면 위에서 돌아가므로 여기 올 일은 없다


def note_stock_change(alerted: dict, item_id: str, datekey: str, name: str,
                      date_str: str, url: str, ref_slots: list, now_str: str,
                      is_today: bool, notify: bool = True,
                      scope: str = "") -> list[dict]:
    """재고/예약 구성이 직전 회차와 달라졌으면 로그 한 줄. 알릴 게 있으면 payload 목록.

    발송은 호출자가 결정한다 — 같은 날짜에 자리 알림(🎉/🔒/⏳)이 나가는 회차에는
    접는다 (send_stock_change / check_all의 flush 참고). 한 사건에 알림이 두 번
    울리면 정작 잡아야 할 자리 알림이 묻힌다. 로그의 📊 줄은 접지 않는다 — 재고·예약
    증감은 자리 알림 본문에 없는 정보다.

    자리가 사라졌을 때 그게 "팔린 것"인지 "업체가 내린 것"인지는 예약 수를 봐야
    갈리는데, 종전에는 그 숫자가 상태 줄에 스쳐 지나갈 뿐이라 로그를 나중에 훑어야
    알 수 있었다 (2026-09-08 하겐다즈: 09:11→10:09 사이 09-08 15:00·17:00과
    09-09 18:00이 사라졌는데 예약 수는 21 그대로였다 — 팔린 게 아니라 업체가 그
    시간대를 내린 것이었다).
    상태가 바뀐 그 순간에만 한 번 알려, 로그를 열어 볼 시점을 놓치지 않게 한다.

    "한 번만"은 스냅샷을 매 회차 갱신해서 지킨다. 같은 상태가 이어지는 동안에는
    prev == cur이라 아무것도 나가지 않고, 다음 변화 때 다시 한 번 나간다.

    scope: 이 스냅샷이 담는 감시 시간 범위("11:00-12:00", 하루 전체면 ""). 스냅샷은
    감시 범위 안 슬롯만 담으므로, 범위가 바뀌면 직전 회차와 비교 대상 자체가 달라진다.
    그 회차는 "감시 날짜/시간 변경"으로 알리고 본문에는 감시 중 시간대의 재고·잔여
    증감만 적는다 — 범위 밖으로 나간 시간대까지 "사라짐"으로 늘어놓으면 업체가 자리를
    내린 것과 구별이 안 된다 (2026-09-09 마녀공장: 감시를 11:00-12:00으로 좁힌 직후
    12:30~18:00 15개가 "사라짐"으로 나갔는데, 괄호 안 숫자는 빠지기 직전 값 그대로라
    정작 변한 게 없어 보였다).

    is_today: 오늘 날짜면 True. 시간이 지나 목록에서 빠진 시간대는 fetch_slots가
    걸러낸 것뿐이므로 변경으로 치지 않는다. 기준 시각은 회차 머리의 now_str이 아니라
    지금 이 순간을 쓴다 — 한 회차가 1분을 넘기면 회차가 시작된 뒤 지나간 슬롯이
    "업체가 내렸다"로 잘못 잡힌다.
    """
    now_hhmm = (datetime.now(timezone(timedelta(hours=9))).strftime("%H:%M")
                if is_today else None)
    key = f"{item_id}:{datekey}{STOCK_KEY_SUFFIX}"
    scope_key = f"{item_id}:{datekey}{SCOPE_KEY_SUFFIX}"
    cur = slot_stock_map(ref_slots)
    prev = alerted.get(key)
    # 스냅샷은 감시 범위 안 슬롯만 담는다 → 범위가 바뀌면 비교 대상 자체가 달라진다.
    # 처음 보는 항목(범위 기록이 없는 스냅샷)은 '그대로'로 본다. 안 그러면 이 코드가
    # 처음 도는 회차에 멀쩡한 감시가 전부 범위 변경으로 잡힌다.
    prev_scope = alerted.get(scope_key, scope)
    alerted[key] = cur
    alerted[scope_key] = scope
    # 스냅샷이 실제로 달라진 회차에만 시각을 남긴다. 매 회차 찍으면 파일 내용이 늘
    # 바뀌어 booking_alerted.json이 회차마다 커밋된다 (save_alerted는 내용이 같으면
    # 쓰지 않는다 - 그 성질이 커밋 수를 붙잡아 주고 있다).
    if prev != cur:
        alerted[f"{item_id}{STOCK_AT_SUFFIX}"] = (
            datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds"))
    if not isinstance(prev, dict) or prev == cur:
        return []

    # parts는 로그 한 줄용(업체·예약 섞어서 한눈에), stock_parts/booking_parts는
    # 알림용이다. 한 회차에 둘이 겹치면 알림을 나눠 보내는데, 그때 본문에 상대편
    # 숫자까지 늘어놓으면 나눈 보람이 없다.
    parts: list[str] = []
    stock_parts: list[str] = []
    booking_parts: list[str] = []
    ignored: set = set()
    removed = added = False
    stock_moved = booking_moved = False
    booked_delta = 0
    for t in sorted(set(prev) | set(cur)):
        a, b = prev.get(t), cur.get(t)
        if a == b:
            continue
        if b is None:
            if now_hhmm is not None and t <= now_hhmm:
                ignored.add(t)          # 시간이 지나 빠진 슬롯 — 변경이 아니다
                continue
            removed = stock_moved = True
            parts.append(f"{t} 사라짐(재고 {a[0]}/예약 {a[1]})")
            stock_parts.append(f"{t} 사라짐(재고 {a[0]}/예약 {a[1]})")
        elif a is None:
            added = stock_moved = True
            parts.append(f"{t} 새로 열림(재고 {b[0]}/예약 {b[1]})")
            stock_parts.append(f"{t} 새로 열림(재고 {b[0]}/예약 {b[1]})")
        else:
            booked_delta += b[1] - a[1]
            seg = []
            if a[0] != b[0]:
                stock_moved = True
                seg.append(f"재고 {a[0]}→{b[0]}")
                stock_parts.append(f"{t} 재고 {a[0]}→{b[0]}")
            if a[1] != b[1]:
                booking_moved = True
                seg.append(f"예약 {a[1]}→{b[1]}")
                booking_parts.append(f"{t} 예약 {a[1]}→{b[1]}")
            parts.append(f"{t} " + ", ".join(seg))
    if not parts:
        return []

    # 지나서 빠진 슬롯은 총합 비교에서도 뺀다 (그걸 남기면 오늘 날짜는 하루 종일
    # "재고 줄어듦"으로 보인다).
    p_stock   = sum(v[0] for t, v in prev.items() if t not in ignored)
    p_booking = sum(v[1] for t, v in prev.items() if t not in ignored)
    c_stock   = sum(v[0] for v in cur.values())
    c_booking = sum(v[1] for v in cur.values())
    if prev_scope != scope:
        # 감시 날짜/시간을 바꾼 회차. 범위 밖으로 나간 시간대는 업체가 내린 게
        # 아니라 우리가 안 보기로 한 것이므로, 지금 감시 중인 시간대의 증감만 적는다.
        label = SCOPE_CHANGE_LABEL
        scope_parts = _scope_change_parts(prev, cur)
        shown = scope_parts[:STOCK_CHANGE_MAX_PARTS]
        detail = (", ".join(shown)
                  + (f" 외 {len(scope_parts) - len(shown)}건" if len(scope_parts) > len(shown) else "")
                  ) if scope_parts else "시간대 별 재고 변동 없음"
        summary = (f"감시 {_scope_label(prev_scope)}→{_scope_label(scope)} · "
                   f"재고 {c_stock} · 잔여 {c_stock - c_booking}")
        print(f"[{now_str}] 📊 {name} {date_str} {summary} · {label} — {detail}", flush=True)
        record_history("scope", item_id, name, date=datekey, change=label,
                       scope=[prev_scope, scope], stock=c_stock, booked=c_booking,
                       slots=_slot_delta(prev, cur, ignored))
        # 업체도 예약도 움직이지 않았다 — 내가 비교 기준을 바꾼 회차다. 내가 한 일을
        # 되돌려 알릴 이유가 없어 기본은 로그까지다 (SCOPE_CHANGE_NTFY=1로 다시 켠다).
        if not (notify and SCOPE_CHANGE_NTFY):
            return []
        return [{"title": f"⚙️ {name} {label} — 비교 기준 다시 잡음",
                 "body": f"{date_str} {summary}\n{detail}", "url": url}]

    icon, kind = _change_kind(stock_moved, booking_moved)
    # 업체가 자리를 건드린 회차면 그쪽 라벨이 제목이 된다. 예약만 움직인 회차는
    # 로그에만 남으므로 라벨도 로그용이다.
    label = (_stock_change_label(removed, added, p_stock, c_stock) if stock_moved
             else _booking_change_label(booked_delta))

    def _detail(src: list[str]) -> str:
        shown = src[:STOCK_CHANGE_MAX_PARTS]
        return ", ".join(shown) + (f" 외 {len(src) - len(shown)}건" if len(src) > len(shown) else "")

    detail = _detail(parts)
    # 잔여(= 재고 - 예약)를 같이 적는다. 정작 궁금한 "지금 몇 자리 잡을 수 있나"는
    # 재고도 예약도 아닌 이 숫자다.
    summary = (f"재고 {p_stock}→{c_stock} · 예약 {p_booking}→{c_booking} · "
               f"잔여 {p_stock - p_booking}→{c_stock - c_booking}")

    print(f"[{now_str}] 📊 {name} {date_str} {summary} · {kind}({label}) — {detail}", flush=True)
    # 로그 줄과 같은 사건을 구조화해 남긴다. 알림을 보내든 말든(notify) 기록은 한다 —
    # 알림을 끈 항목의 재고 흐름을 보고 싶다는 게 이 파일을 만든 이유다.
    record_history("stock", item_id, name, date=datekey, change=f"{kind}({label})",
                   stock=[p_stock, c_stock], booked=[p_booking, c_booking],
                   slots=_slot_delta(prev, cur, ignored), scope=scope)
    if not notify:
        return []
    # 알림은 업체가 자리를 넣고 뺀 회차에만 보낸다. 예약이 들고 난 것은 로그까지다 —
    # 자리가 새로 난 건 🎉 자리 알림이 이미 알리고(같은 사건에 두 번 울릴 뿐이다),
    # 예약이 차서 자리가 빠진 건 받아 봐야 할 게 없다. 언제 없어졌는지는 📊 로그 줄에
    # 그대로 남아 나중에 되짚을 수 있다.
    if not stock_moved:
        return []

    out = [{"title": f"📦 {name} 재고 변동 — {label}",
            "body": f"{date_str} {summary}\n{_detail(stock_parts)}", "url": url}]
    # 업체가 자리를 건드린 회차에 예약까지 들어왔으면 한 알림에 섞지 않고 따로 보낸다.
    # 섞으면 재고 5→8·예약 1→4가 한 줄에 붙어, 업체가 연 자리인지 남이 잡아간 자리인지
    # 읽어 내야 한다. 예약이 빠진 쪽(취소표)은 따로 보내지 않는다 — 그건 🎉 자리
    # 알림이 이미 알린다.
    if booked_delta > 0:
        out.append({"title": f"🎟️ {name} 예약 발생",
                    "body": f"{date_str} {summary}\n{_detail(booking_parts)}", "url": url})
    return out


def send_stock_change(ntfy_topic: str, payload: dict) -> bool:
    """note_stock_change가 만든 재고 변경 알림을 실제로 보낸다. 보냈으면 True."""
    if not (ntfy_topic and STOCK_CHANGE_NTFY):
        return False
    send_ntfy(ntfy_topic, payload["title"], payload["body"], payload["url"])
    return True


def prune_stock_records(alerted: dict, today_str: str) -> None:
    """지난 날짜의 재고 스냅샷(감시 범위 기록 포함)을 지운다. 안 지우면 상태 파일이 계속 커진다."""
    for k in list(alerted.keys()):
        if not k.endswith((STOCK_KEY_SUFFIX, SCOPE_KEY_SUFFIX)):
            continue
        parts = k.split(":")
        if len(parts) >= 3 and len(parts[-2]) == 10 and parts[-2] < today_str:
            alerted.pop(k)


def drop_stale_stock(alerted: dict, item_id: str, name: str, live_dates, today_str: str,
                     now_str: str = "") -> list[str]:
    """이번 회차에 판매 날짜로 안 잡힌 날의 재고 스냅샷을 지운다. 지운 날짜 목록을 돌려준다.

    판매 일정에서 빠진 날짜는 더 감시하지 않으니 스냅샷도 갱신되지 않는다. 그대로 두면
    재고 페이지가 마지막 숫자를 계속 '자리 있음'으로 보여 준다 — 2026-12-07 티파니앤코:
    12/21~23이 12/1에 잡힌 '잔여 5~6'으로 남았는데, 그 사이 판매 일정은 12/20까지로
    줄어 예약 페이지에는 그 날짜가 없었다. 날짜가 다시 판매로 잡히면 처음 보는 날처럼
    새 스냅샷을 만든다 (직전 스냅샷이 없으면 변동 알림을 보내지 않는다).
    """
    live = set(live_dates)
    prefix = f"{item_id}:"
    dropped = []
    for k in list(alerted.keys()):
        if not (k.startswith(prefix) and k.endswith((STOCK_KEY_SUFFIX, SCOPE_KEY_SUFFIX))):
            continue
        datekey = k[len(prefix):].split(":", 1)[0]
        if len(datekey) != 10 or datekey < today_str or datekey in live:
            continue
        alerted.pop(k)
        if k.endswith(STOCK_KEY_SUFFIX):
            dropped.append(datekey)
    if dropped:
        print(f"[{now_str}] — {name} 판매 일정에서 빠진 날짜 재고 기록 정리: "
              f"{', '.join(sorted(dropped))}", flush=True)
    return sorted(dropped)


def _auto_book_cfg(item: dict) -> dict | None:
    """monitors.json의 auto_book 설정 정규화. 비활성/미설정이면 None.

    auto_book: true (하위 호환) 또는 객체:
      {enabled, dates[], times[](HH:MM 또는 HH:MM-HH:MM), accounts[](우선순위),
       count, mode("immediate"|"scheduled"), start_at(ISO), spread, account_prefs}
    빈 목록 = 모든 날짜/시간/계정 대상.
    """
    ab = item.get("auto_book")
    if not ab:
        return None
    if not isinstance(ab, dict):
        ab = {}
    cfg = {
        "enabled": ab.get("enabled", True),
        "dates": ab.get("dates", item.get("auto_book_dates") or []),
        "times": ab.get("times") or [],
        "accounts": ab.get("accounts") or [],
        "count": int(ab.get("count") or item.get("auto_book_count") or 1),
        "mode": ab.get("mode", "immediate"),
        "start_at": ab.get("start_at"),
        "saved_at": ab.get("saved_at"),
        # 계정끼리 날짜·시간을 나눠 잡는다 (auto_book_worker.plan_accounts). 기본 켬.
        "spread": ab.get("spread", True) is not False,
        # {"계정번호": {"dates": [...], "times": [...]}} — 계정별로 먼저 노릴 날짜·시간
        "account_prefs": ab.get("account_prefs") if isinstance(ab.get("account_prefs"), dict) else {},
    }
    return cfg if cfg["enabled"] else None


def _match_time(t: str, patterns: list) -> bool:
    """"HH:MM"이 설정 패턴(정확한 시각 또는 "HH:MM-HH:MM" 범위)과 일치하는지."""
    if not patterns:
        return True
    for p in patterns:
        p = str(p).strip()
        if "-" in p[3:]:
            a, b = p.split("-", 1)
            if a.strip() <= t <= b.strip():
                return True
        elif t == p:
            return True
    return False


# 항목 상태를 통째로 비울 때도 남겨야 하는 키.
# 자동예약 기록은 "지금 이 슬롯이 어떤 상태냐"가 아니라 "이미 잡았다/시도 중이다"라는
# 사실이라, 예약창이 닫혔다고 같이 지우면 안 된다. 지우면 다음 회차에
# sync_auto_book_state가 워커 기록을 다시 넣으면서 "예약 성공 확인" 로그가 매 회차
# 반복되고(2026-08-11 TFT 스탬프투어), 워커 기록까지 사라진 상황에선 이미 잡은
# 예약을 다시 잡으러 간다.
AUTO_BOOK_KEY_SUFFIXES = (":auto_booked", ":auto_book_state")


def slot_totals(ref_slots: list) -> tuple[int, int]:
    """슬롯 목록의 (재고, 예약) 합계."""
    return (sum(s.get("unitStock", 0) for s in ref_slots),
            sum(s.get("unitBookingCount", 0) for s in ref_slots))


def daily_note(slot_pair: tuple, daily_pair: tuple) -> str:
    """슬롯 합계와 일별 요약이 어긋날 때만 일별 값을 덧붙인다.

    두 값은 네이버의 서로 다른 엔드포인트에서 온다 — 슬롯은 hourlySchedule(하루치),
    일별은 schedule(90일치)이다. 같은 재고를 따로 캐시해서, 예약이 막 들어간 직후에는
    일별이 1분쯤 뒤처진다. 게다가 일별 합계에는 영업시간 밖·이미 지난 시간대 몫까지
    들어 있어 구조적으로도 더 크다.

    자리 판정은 언제나 슬롯 기준이므로 로그도 슬롯을 앞세우고, 일별은 어긋날 때만
    참고로 붙인다. 종전에는 판정과 무관한 일별 숫자만 찍어서, 자리가 없다고 판정한
    줄에 "재고:28 / 예약:27"이 붙어 나왔다 (2026-08-31 하겐다즈 09-10).
    """
    return "" if slot_pair == daily_pair else f" · 일별:{daily_pair[0]}/{daily_pair[1]}"


def forget_slots(alerted: dict, alert_key: str) -> bool:
    """그 날짜의 '자리 있음' 기록을 지우고, 지울 게 있었는지(=자리가 방금 사라졌는지) 알린다.

    닫힘 상태에서 알린 자리(:closed)까지 같이 지운다. 종전에는 이 키를 남겨 둬서,
    같은 자리가 팔렸다가 다시 나와도 "이미 알린 자리"로 취급돼 🔒 알림이 두 번 다시
    나가지 않았다.
    """
    had = alerted.pop(alert_key, None) is not None
    had = (alerted.pop(f"{alert_key}:closed", None) is not None) or had
    alerted.pop(f"{alert_key}:pre", None)
    return had


def purge_item_keys(alerted: dict, item_prefix: str, keep: tuple = (),
                    keep_suffix: tuple = ()) -> None:
    """{item_id}: 로 시작하는 상태 키를 비운다 (자동예약 기록은 보존)."""
    for k in list(alerted.keys()):
        if not k.startswith(item_prefix) or k in keep:
            continue
        if k.endswith(AUTO_BOOK_KEY_SUFFIXES) or (keep_suffix and k.endswith(keep_suffix)):
            continue
        alerted.pop(k)


def load_auto_book_state(from_github: bool = True) -> dict:
    """자동예약 워커가 남긴 실행 결과(auto_book_state.json)를 읽는다.

    워커는 모니터와 다른 job/러너에서 돌기 때문에 결과는 저장소를 통해서만
    전달된다. 커밋 직후에도 바로 보이도록 캐시를 우회해서 받아온다.
    """
    if from_github:
        try:
            resp = requests.get(f"{GITHUB_RAW_AUTOBOOK_STATE_URL}?t={int(time.time())}",
                                headers={"Cache-Control": "no-cache"}, timeout=10)
            if resp.status_code == 404:
                return {}   # 아직 자동예약이 한 번도 돌지 않음
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            print(f"[경고] auto_book_state.json 읽기 실패, 로컬 파일 사용: {exc}", flush=True)
    try:
        if AUTO_BOOK_STATE_FILE.exists():
            return json.loads(AUTO_BOOK_STATE_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[경고] 로컬 auto_book_state.json 읽기 실패: {exc}", flush=True)
    return {}


def sync_auto_book_state(monitors: list, alerted: dict) -> None:
    """워커의 실행 결과를 모니터 상태(alerted)에 반영.

      - 모든 계정 예약 성공 기록을 {id}:auto_booked로 가져와 이후 디스패치를 멈춘다
        (워커는 모든 계정이 성공했을 때만 booked를 남긴다 — 일부 성공이면 계속 시도)
      - 디스패치한 실행이 끝났으면 dispatched_at을 지워 다음 시도를 허용한다
    상태 파일을 못 읽으면 아무것도 건드리지 않는다 (실행 중으로 간주하고 대기).
    """
    remote = load_auto_book_state()
    for item in monitors:
        item_id = item.get("id", item.get("name", ""))
        if not item_id:
            continue
        name = item.get("name", item_id)
        entry = remote.get(item_id) or {}
        cfg = _auto_book_cfg(item)
        booked_key = f"{item_id}:auto_booked"

        # 워커 기록이 없으면 기존 로컬 기록(구버전 인라인 실행분)을 그대로 존중한다
        booked = entry.get("booked")
        if not isinstance(booked, dict):
            prev = alerted.get(booked_key)
            booked = prev if isinstance(prev, dict) else None
        if booked:
            booked_at = _parse_dt(booked.get("at"))
            saved_dt = _parse_dt(cfg.get("saved_at")) if cfg else None
            if booked_at and saved_dt and booked_at < saved_dt:
                # 예약 성공 이후 설정을 다시 저장하면(saved_at 갱신) 자동예약 재무장
                if booked_key in alerted:
                    print(f"  [자동예약] {name} — 설정 재저장 감지, 자동예약 재무장", flush=True)
                alerted.pop(booked_key, None)
            else:
                if booked_key not in alerted:
                    # 예약번호가 없으면 완료 화면을 문구/URL로만 확인했다는 뜻이라,
                    # 실제로 잡혔는지 예약 내역에서 한 번 확인할 근거를 같이 남긴다.
                    no = booked.get("confirm_no")
                    proof = f"예약번호 {no}" if no else "예약번호 미확인 — 예약 내역 확인 권장"
                    print(f"  [자동예약] {name} 예약 성공 확인 ({booked.get('date')} "
                          f"{booked.get('time') or ''}, {proof}) — 이후 시도 중단", flush=True)
                alerted[booked_key] = booked

        state_key = f"{item_id}:auto_book_state"
        state = alerted.get(state_key)
        if not isinstance(state, dict) or not state.get("dispatched_at"):
            continue
        last = entry.get("last_run")
        if not isinstance(last, dict):
            continue
        last_at = _parse_dt(last.get("at"))
        disp_at = _parse_dt(state["dispatched_at"])
        if last_at and disp_at and last_at >= disp_at:
            state.pop("dispatched_at", None)
            state.pop("prewait", None)
            if (AUTO_BOOK_BLOCKED_BACKOFF_MIN > 0 and last.get("unbookable")
                    and last.get("sig") == state.get("sig")):
                # 예약 페이지가 이 슬롯을 "선택 불가"로 막았다 → 지금 다시 띄워도 결과가 같다.
                # API가 계속 "자리 있음"이라고 답하는 동안 2분마다 헛도는 것을 막는다.
                state["blocked_until"] = (datetime.now(timezone(timedelta(hours=9)))
                                          + timedelta(minutes=AUTO_BOOK_BLOCKED_BACKOFF_MIN)
                                          ).isoformat(timespec="seconds")
                print(f"  [자동예약] {name} — 페이지가 선택 불가로 막은 슬롯 "
                      f"({state.get('sig')}) → {AUTO_BOOK_BLOCKED_BACKOFF_MIN}분간 재시도 보류", flush=True)
            alerted[state_key] = state
            print(f"  [자동예약] {name} 실행 종료: "
                  f"{'성공' if last.get('success') else '실패'} — {last.get('message', '')}", flush=True)


def dispatch_auto_book(item_id: str, datekey: str, times: list, sig: str,
                       attempt: int, detected_at: str = "",
                       check_cookies: bool = False) -> tuple[bool, str]:
    """autobook.yml 워크플로를 실행 요청한다. (성공여부, 오류메시지) 반환.

    detected_at(자리 감지 시각)은 워커가 "감지 → 예약 시작" 지연을 로그로 남기는 데 쓴다.
    """
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    repo = os.environ.get("GITHUB_REPOSITORY", "DuckOnDesk/naver-booking-monitor")
    ref = os.environ.get("AUTO_BOOK_WORKFLOW_REF") or os.environ.get("GITHUB_REF_NAME") or "main"
    if not token:
        return False, "GITHUB_TOKEN 없음 (monitor.yml의 env 설정 확인)"
    api = f"https://api.github.com/repos/{repo}/actions/workflows/{AUTO_BOOK_WORKFLOW}/dispatches"
    payload = {
        "ref": ref,
        "inputs": {
            "item_id": item_id,
            "date": datekey,
            "times": ",".join(times),
            "sig": sig,
            "attempt": str(attempt),
            "detected_at": detected_at,
        },
    }
    if check_cookies:
        payload["inputs"]["check_cookies"] = "1"
    try:
        resp = requests.post(api, json=payload, timeout=15, headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
    except Exception as exc:
        return False, f"디스패치 요청 실패: {exc}"
    if resp.status_code in (201, 204):
        return True, ""
    return False, f"디스패치 실패 (HTTP {resp.status_code}): {resp.text[:200]}"


def _date_only(value) -> str | None:
    """"2026-08-01T00:00:00+09:00" 같은 값에서 날짜(YYYY-MM-DD)만 뽑는다."""
    if not value:
        return None
    s = str(value).strip()[:10]
    return s if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) else None


def booking_period(cache_entry: dict) -> tuple[str | None, str | None]:
    """해당 예약 장소에 등록된 예약 기간 (시작일, 종료일). 모르면 (None, None).

    schedule_cache.json이 탐색해 둔 실제 예약 가능 기간(available_start~available_end)을
    우선 쓰고, 그게 없으면 네이버가 알려주는 판매 기간(saleStartDate~saleEndDate)을 쓴다.
    자동예약에서 날짜를 지정하지 않았을 때의 탐색 범위가 이 기간이다.
    """
    if not isinstance(cache_entry, dict):
        return None, None
    start = (_date_only(cache_entry.get("available_start"))
             or _date_only(cache_entry.get("sale_start_date")))
    end = (_date_only(cache_entry.get("available_end"))
           or _date_only(cache_entry.get("sale_end_date")))
    return start, end


def in_booking_period(datekey: str, period: tuple | None) -> bool:
    """datekey가 등록된 예약 기간 안인지. 기간을 모르면(양쪽 다 None) 항상 True."""
    start, end = period if period else (None, None)
    if start and datekey < start:
        return False
    if end and datekey > end:
        return False
    return True


def _period_label(period: tuple | None) -> str:
    start, end = period if period else (None, None)
    return f"{start or '?'}~{end or '?'}"


def load_schedule_cache(from_github: bool = False) -> dict:
    """schedule_cache.json 로드 (팝업별 등록된 예약 기간).

    워커처럼 체크아웃 시점이 뒤처질 수 있는 곳에서는 from_github=True로 최신본을 읽는다.
    """
    if from_github:
        try:
            resp = requests.get(f"{GITHUB_RAW_BASE}/schedule_cache.json", timeout=10)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict):
                return data
        except Exception as exc:
            print(f"[경고] GitHub에서 schedule_cache.json 읽기 실패, 로컬 파일 사용: {exc}", flush=True)
    try:
        if SCHEDULE_CACHE_FILE.exists():
            data = json.loads(SCHEDULE_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception as exc:
        print(f"[경고] schedule_cache.json 읽기 실패: {exc}", flush=True)
    return {}


def item_booking_period(item: dict, cache: dict) -> tuple[str | None, str | None]:
    """monitors.json 항목 + schedule_cache로 그 장소에 등록된 예약 기간을 구한다."""
    parsed = parse_naver_url(item.get("url", ""))
    if not parsed:
        return None, None
    key = f"{parsed['service_id']}_{parsed['biz_id']}_{parsed['item_id']}"
    return booking_period(cache.get(key) or {})




def cookie_check_auto_book(item: dict, item_id: str, cfg: dict, alerted: dict) -> None:
    """예약 시작 시각 30분쯤 전에 계정 쿠키 점검을 띄운다 (시작 시각마다 한 번).

    오픈 대기 실행도 로그인을 먼저 확인하지만 그건 8분 전이라, 만료를 알아도 갱신할
    시간이 없다. 결과(정상/만료 계정)는 워커가 ntfy로 바로 알린다.
    """
    key = f"{item_id}:cookie_check"
    if alerted.get(key) == cfg["start_at"] or alerted.get(f"{item_id}:auto_booked"):
        return
    name = item.get("name", item_id)
    ok, err = dispatch_auto_book(item_id, "", [], "cookie_check", 0, check_cookies=True)
    if not ok:
        print(f"  [자동예약] {name} 쿠키 점검 실행 요청 실패 — {err} (다음 회차에 재시도)", flush=True)
        return
    alerted[key] = cfg["start_at"]
    print(f"  [자동예약] {name} — 오픈 전 쿠키 점검 실행 요청 (결과는 알림으로)", flush=True)


def prewait_auto_book(item: dict, item_id: str, cfg: dict, start_at: datetime,
                      sched_cache: dict, alerted: dict) -> None:
    """예약 시작 시각 몇 분 전에 자동예약 워크플로를 미리 띄운다 (오픈 대기).

    종전에는 시작 시각이 지나야 자리 탐색을 시작했고, 자리를 본 뒤에야 워크플로를
    띄웠다. 1분 주기 감시 + 러너 기동·브라우저 준비로 오픈 뒤 1~2분이 지나서야
    예약을 누를 수 있었다. 2026-10-16 어바웃톤은 17:00 오픈, 300석이 41초 안에
    매진돼 첫 탐색(17:00:41) 때 이미 자리가 없었다 — 시도조차 못 했다.
    지금은 워커가 미리 떠서 로그인·페이지를 띄워 둔 채 정각에 바로 누른다.

    시작 시각마다 한 번만 띄운다 ({id}:prewait에 그 시각을 남긴다).
    """
    key = f"{item_id}:prewait"
    if alerted.get(key) == cfg["start_at"] or alerted.get(f"{item_id}:auto_booked"):
        return
    name = item.get("name", item_id)
    open_day = start_at.date().isoformat()
    if cfg["dates"]:
        days = sorted(d for d in cfg["dates"] if d >= open_day)
        datekey = days[0] if days else None
    else:
        # 날짜 미지정 = 등록된 예약 기간 → 그 첫날 (오픈일보다 앞이면 오픈일)
        p_start, p_end = item_booking_period(item, sched_cache)
        datekey = max(p_start, open_day) if p_start else None
        if datekey and p_end and datekey > p_end:
            datekey = None
    if not datekey:
        print(f"  [자동예약] {name} — 예약 날짜를 몰라 오픈 대기를 띄우지 못함 "
              f"(자동예약 날짜를 지정해 주세요) — 시작 시각 이후 탐색으로 진행", flush=True)
        alerted[key] = cfg["start_at"]
        return

    now_kst = datetime.now(timezone(timedelta(hours=9)))
    sig = f"{datekey}|prewait"
    ok, err = dispatch_auto_book(item_id, datekey, [], sig, 1,
                                 start_at.isoformat(timespec="seconds"))
    if not ok:
        print(f"  [자동예약] {name} 오픈 대기 실행 요청 실패 — {err} (다음 회차에 재시도)", flush=True)
        return
    alerted[key] = cfg["start_at"]
    # 실행 중으로 표시해 둔다 — 오픈 직후 감시가 자리를 보고 같은 예약을 또 띄우지 않게
    alerted[f"{item_id}:auto_book_state"] = {
        "sig": sig, "attempts": 1, "prewait": cfg["start_at"],
        "dispatched_at": now_kst.isoformat(timespec="seconds"),
    }
    print(f"  [자동예약] {name} {datekey} — 오픈 대기 실행 요청 "
          f"({start_at.strftime('%H:%M')} 정각에 예약 시도)", flush=True)


def maybe_auto_book(item: dict, item_id: str, url: str, datekey: str,
                    per_slot: list, ntfy_topic: str, alerted: dict,
                    period: tuple | None = None, gate=None) -> None:
    """auto_book이 켜진 항목에서 예약 가능 슬롯 발견 시 자동예약 워크플로를 띄운다.

    실제 예약(Playwright, 계정별 재시도)은 autobook.yml → auto_book_worker.py가
    별도 러너에서 수행한다. 이 함수는 요청만 보내고 몇 초 안에 끝나므로
    예약을 시도하는 동안에도 모니터링 주기가 밀리지 않는다.

    상태는 booking_alerted.json에 저장:
      {id}:auto_booked      예약 성공 기록 (워커 결과를 sync_auto_book_state가 반영)
      {id}:auto_book_state  {"sig": 슬롯 시그니처, "attempts": 횟수,
                             "dispatched_at": 실행 중인 디스패치 시각}
    시도 내역은 워커가 auto_book_log.json에 기록한다 (웹 리포트에서 조회).
    """
    cfg = _auto_book_cfg(item)
    if not cfg:
        return
    if alerted.get(f"{item_id}:auto_booked"):
        return
    name = item.get("name", item_id)
    if cfg["dates"]:
        if datekey not in cfg["dates"]:
            return
    elif not in_booking_period(datekey, period):
        # 날짜 미지정 = "등록된 예약 기간 전체"가 대상 → 기간 밖 날짜는 시도하지 않는다
        print(f"  [자동예약] {name} {datekey} — 등록된 예약 기간({_period_label(period)}) 밖이라 건너뜀",
              flush=True)
        return

    now_kst = datetime.now(timezone(timedelta(hours=9)))
    if cfg["mode"] == "scheduled" and cfg["start_at"]:
        start_at = _parse_dt(cfg["start_at"])
        if start_at and now_kst < start_at:
            return

    times = [t for t, _ in per_slot if _match_time(t, cfg["times"])]
    if not times:
        return
    # 일 단위 상품은 워커에 넘길 시간대가 없다. 시그니처는 그대로 두고 시간 목록만
    # 비워 보내, 워커가 예약 페이지에서 직접 슬롯을 찾게 한다.
    dispatch_times = [] if times == [DAY_UNIT_TIME] else times
    sig = f"{datekey}|{','.join(times)}"
    state_key = f"{item_id}:auto_book_state"
    state = alerted.get(state_key)
    # 오픈 대기 실행이 아직 돌고 있으면 그 상태를 그대로 둔다 (시그니처가 달라도)
    if not isinstance(state, dict) or (state.get("sig") != sig and not state.get("prewait")):
        prev = state if isinstance(state, dict) else {}
        state = {"sig": sig, "attempts": 0}
        # 날짜를 지정한 항목은 워커 하나가 지정 날짜 전부를 계정끼리 나눠 잡는다
        # (auto_book_worker.plan_accounts). 그래서 다른 날짜가 떠도 실행 중 표시를 살려
        # 워커가 둘 뜨지 않게 한다 — 둘이 뜨면 같은 계정이 두 번 예약을 누른다.
        # 날짜 미지정(예약 기간 전체)은 종전대로 날짜마다 따로 띄운다.
        if prev.get("dispatched_at") and cfg["dates"]:
            state["dispatched_at"] = prev["dispatched_at"]

    # 이미 실행 중이면 중복 디스패치하지 않는다. 결과가 올라오면
    # sync_auto_book_state가 dispatched_at을 지워 다음 시도를 열어준다.
    dispatched_at = _parse_dt(state.get("dispatched_at"))
    if dispatched_at:
        waited_min = (now_kst - dispatched_at).total_seconds() / 60
        if waited_min < AUTO_BOOK_DISPATCH_TIMEOUT_MIN:
            print(f"  [자동예약] {name} {datekey} — 예약 실행 중 ({waited_min:.1f}분 경과), 감시 계속", flush=True)
            alerted[state_key] = state
            return
        print(f"  [자동예약] {name} — {AUTO_BOOK_DISPATCH_TIMEOUT_MIN}분간 실행 결과 없음, 재시도", flush=True)
        state.pop("dispatched_at", None)
        state.pop("prewait", None)

    # 예약 페이지가 "선택 불가"로 막았던 슬롯이면 잠시 쉰다 (API가 계속 자리 있다고 답해도)
    blocked_until = _parse_dt(state.get("blocked_until"))
    if blocked_until:
        if now_kst < blocked_until:
            print(f"  [자동예약] {name} {datekey} — 페이지에서 선택 불가로 확인된 슬롯, "
                  f"{(blocked_until - now_kst).total_seconds() / 60:.0f}분 뒤 재시도", flush=True)
            alerted[state_key] = state
            return
        state.pop("blocked_until", None)

    if AUTO_BOOK_MAX_ATTEMPTS and state["attempts"] >= AUTO_BOOK_MAX_ATTEMPTS:
        alerted[state_key] = state
        return

    # 예약을 누르기 직전에는 예약창 상태를 반드시 최신으로 본다. 확인 주기를
    # 5분으로 늘린 탓에 닫힌 페이지에 대고 예약을 시도하는 것이 가장 큰 손해다.
    if gate is not None:
        fresh = not gate.checked
        if not gate.verify_open():
            print(f"  [자동예약] {name} {datekey} — 예약 직전 예약창 재확인: 닫힘, 시도 생략", flush=True)
            alerted[state_key] = state
            return
        if fresh:
            print(f"  [자동예약] {name} — 예약 직전 예약창 재확인: 열림", flush=True)

    state["attempts"] += 1

    cap_label = f"/{AUTO_BOOK_MAX_ATTEMPTS}" if AUTO_BOOK_MAX_ATTEMPTS else " (모든 계정 성공/OFF까지 계속)"
    detected_at = now_kst.isoformat(timespec="seconds")

    ok, err = dispatch_auto_book(item_id, datekey, dispatch_times, sig, state["attempts"], detected_at)
    if ok:
        state["dispatched_at"] = detected_at
        print(f"  [자동예약] {name} {datekey} {','.join(times[:5])} — "
              f"예약 워크플로 실행 요청 {state['attempts']}{cap_label}", flush=True)
    else:
        print(f"  [자동예약] {name} — {err}", flush=True)
        if state["attempts"] == 1 and ntfy_topic:
            send_ntfy(ntfy_topic, f"⚠️ {name} 자동예약 실행 요청 실패",
                      f"{datekey} — {err}\n직접 예약을 시도해보세요!", url)
    alerted[state_key] = state


def sweep_auto_book_period(item: dict, item_id: str, url: str, parsed: dict,
                           all_summary: list, period: tuple, covered: set,
                           cutoff_date, ntfy_topic: str, alerted: dict, gate=None,
                           cutoff_dt=None) -> None:
    """자동예약 날짜를 지정하지 않은 항목의 남은 예약 기간을 마저 훑는다.

    자동예약에서 날짜를 비워 두면 "등록된 예약 기간 전체"가 대상이다. 그런데 감시
    날짜(target_dates)를 좁게 잡아 둔 항목은 메인 루프가 그 날짜만 돌기 때문에,
    기간 안의 나머지 날짜는 자리가 나도 자동예약이 걸리지 않았다.

    메인 루프가 이미 확인한 날짜(covered)는 건너뛰므로, 추가 조회는 기간 안에서
    아직 안 본 "예약 가능 슬롯이 있는 날짜"에만 발생한다.
    """
    cfg = _auto_book_cfg(item)
    if not cfg or cfg["dates"]:
        return                      # 날짜를 지정한 항목은 그 날짜만 대상
    if alerted.get(f"{item_id}:auto_booked"):
        return
    start, end = period if period else (None, None)
    if not start and not end:
        return                      # 예약 기간을 모르면 기존 동작(메인 루프)만 유지

    name = item.get("name", item_id)
    today_str = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    by_date = {d.get("dateKey"): d for d in all_summary}
    extra = sorted(
        d["dateKey"] for d in all_summary
        if (d.get("hasBookableSlots") or day_has_stock(d)) and d.get("dateKey") not in covered
        and d.get("dateKey", "") >= today_str
        and in_booking_period(d["dateKey"], period)
        and not (cutoff_date and date.fromisoformat(d["dateKey"]) < cutoff_date)
    )
    if not extra:
        return
    if len(extra) > AUTO_BOOK_SWEEP_MAX:
        # 기간이 아주 긴 항목에서 한 회차에 API를 과도하게 쓰지 않도록 앞쪽(가까운 날짜)만
        print(f"  [자동예약] {name} — 예약 기간 내 추가 날짜 {len(extra)}개 중 "
              f"가까운 {AUTO_BOOK_SWEEP_MAX}개만 이번 회차에 확인", flush=True)
        extra = extra[:AUTO_BOOK_SWEEP_MAX]
    log_state(f"{item_id}:sweep",
              f"  [자동예약] {name} — 날짜 미지정: 예약 기간({_period_label(period)}) 중 "
              f"감시 대상 밖 날짜 {len(extra)}개 추가 확인: {', '.join(extra[:5])}"
              f"{' 외' if len(extra) > 5 else ''}", stamp=False)
    for datekey in extra:
        slot_info = fetch_day_slots(parsed, datekey, by_date.get(datekey))
        if not slot_info["queried"]:
            continue
        per_slot = [
            (s["unitStartTime"][11:16], s.get("unitStock", 0) - s.get("unitBookingCount", 0))
            for s in slot_info.get("all_slots", [])
            if s.get("unitStock", 0) - s.get("unitBookingCount", 0) > 0
        ]
        # 메인 루프와 같은 마감 기준을 쓴다. 여기서 안 걸러 내면 예약이 닫힌 회차에
        # 자동예약 워크플로가 뜨고, 워커는 페이지에서 못 고르는 슬롯을 붙들게 된다.
        per_slot, _ = split_by_cutoff(per_slot, datekey, cutoff_dt)
        if not per_slot:
            continue
        maybe_auto_book(item, item_id, url, datekey, per_slot, ntfy_topic, alerted, period, gate)


_CLOSED_URL_PATTERNS  = ["/error/"]
# 예매 기한 자체가 끝난 팝업 (2026-10-24 넷플 잔치: "티켓 예매 / 최종 취소 기한은
# 종료되었습니다"). 그래도 취소표가 API에 자리로 잡혀 🔒 알림은 나가는데, 들어가
# 봐도 잡을 수 없다는 걸 알림에서 바로 알 수 있게 닫힘 사유에 표시를 단다.
_ENDED_RE = re.compile(r"(예매|예약)[^.]{0,30}?기한[은이]?\s*종료|(예매|예약)[이가]\s*종료")
ENDED_MARK = "[예매 기한 종료]"
_CLOSED_TEXT_PATTERNS = [
    "운영하지 않는 예매 페이지",
    "판매 기간이 아닙니다",
    "판매기간이 아닙니다",
    "예약을 받고 있지 않습니다",
    "예약이 마감되었습니다",
    "더 이상 예약할 수 없습니다",
]

_pw_handle = None    # sync_playwright() 핸들
_pw_browser = None   # 재사용하는 chromium 인스턴스


def _browser_get():
    """살아 있는 chromium을 돌려준다 (없거나 죽었으면 새로 띄운다).

    확인할 때마다 launch/close를 하면 그것만으로 2초가 나간다(실측). 이 프로세스는
    5시간 넘게 살아 있으니 한 번 띄워 계속 쓰는 편이 훨씬 싸다. 다만 브라우저가
    중간에 죽으면 이후 확인이 전부 예외로 떨어지고, 예외는 '열림 간주'로 처리되기
    때문에 닫힘을 영영 감지하지 못한 채 조용히 흘러간다. 그래서 쓸 때마다 연결을
    확인하고 끊겼으면 새로 띄운다.
    """
    global _pw_handle, _pw_browser
    if _pw_browser is not None:
        try:
            if _pw_browser.is_connected():
                return _pw_browser
        except Exception:
            pass
        _browser_close()
    from playwright.sync_api import sync_playwright
    _pw_handle = sync_playwright().start()
    _pw_browser = _pw_handle.chromium.launch(headless=True)
    return _pw_browser


def _browser_close() -> None:
    """브라우저와 playwright 핸들을 정리한다 (실패해도 넘어간다)."""
    global _pw_handle, _pw_browser
    for obj, meth in ((_pw_browser, "close"), (_pw_handle, "stop")):
        try:
            if obj is not None:
                getattr(obj, meth)()
        except Exception:
            pass
    _pw_browser = _pw_handle = None


# 사유 뒤에 페이지 본문을 덧붙일 때 쓰는 구분자. 로그 서명에서 본문을 떼어낼 때도 쓴다.
_NOTE_SEP = " — "


def _page_note(page, limit: int = 80) -> str:
    """리다이렉트된 페이지의 본문 앞부분을 사유에 덧붙일 문자열로.

    네이버는 예약창을 닫을 때 /error/로 보내면서 그 페이지에 이유를 적어 둔다
    ("판매 기간이 아닙니다", "운영하지 않는 예매 페이지" 등). 종전에는 URL만 보고
    바로 빠져나와 그 이유를 버렸다. 그래서 예약창이 왜 열리고 닫히는지 로그만으로는
    알 수 없었다 (2026-08-31 하겐다즈: 72분 닫힘 → 열림, 이유 불명).

    이미 로드된 페이지에서 텍스트만 읽으므로 브라우저를 새로 켜지 않는다 — 회차당
    추가 비용이 없다. 읽기에 실패하면 사유만 비우고 판정은 그대로 둔다.
    """
    try:
        text = " ".join(page.inner_text("body").split())
    except Exception:
        return ""
    return f'{_NOTE_SEP}"{text[:limit]}"' if text else ""


# 예약창 확인(브라우저)은 로그인 쿠키로 페이지를 연다. 예전에는 늘 묶음 첫 계정만
# 써서, 닫힌 항목을 30초마다 다시 여는 동안 그 한 계정에 접속이 몰렸고 네이버가
# 그 계정만 "과다한 요청 시도로 접속을 제한" 했다 (2026-10-22 betty). 이제 계정을
# 돌아가며 쓰고, 제한 페이지를 만난 계정은 한동안 빼 둔다.
# MONITOR_ACCOUNTS: 감시에 쓸 묶음 아이디(쉼표 구분). 비우면 묶음 전체.
# MONITOR_ACCOUNTS_EXCLUDE: 감시에서 뺄 아이디(쉼표 구분). 제한이 걸리면 곤란한
# 계정을 지킨다 (monitor.yml 기본값 khw,betty,maman).
# MONITOR_ANON: 1이면 비로그인으로 먼저 본다 (기본 1). 2026-10-22 진단에서 비로그인
# 으로도 예약 페이지가 그대로 열렸다(로그인 화면으로 보내지 않았다). 다만 로그인해야
# 예약창이 열리는 팝업도 있어서, 비로그인이 로그인 화면을 만난 팝업은 기억해 두고
# 그 팝업만 계정으로 본다 (LOGIN_ITEMS_KEY). monitors.json 항목에 "login": true를
# 넣으면 처음부터 로그인으로 본다. 비로그인이 제한 페이지를 만나면 비로그인만 쉬고,
# 그동안 비로그인 팝업은 '모름'으로 둔다 — 계정으로 넘기지 않는다. 막힌 IP에서 계정을
# 돌려 쓰다 계정이 정지될 위험이 더 크다.
LOGIN_ITEMS_KEY = "gate:needs_login"     # alerted: {"/items/123": 처음 알게 된 시각}
_LOGIN_PAGE_TEXT = ("로그인이 필요", "로그인 후 이용")
_login_items: dict[str, str] = {}        # 비로그인으로는 안 열리는 팝업 (워커가 배운 것)
_login_forced: set[str] = set()          # monitors.json에서 "login": true 인 팝업


def _item_key(url: str) -> str:
    m = re.search(r"/items/\d+", url)
    return m.group(0) if m else url


def _needs_login(url: str) -> bool:
    key = _item_key(url)
    with _monitor_lock:
        return key in _login_forced or key in _login_items


def _mark_login_item(url: str, name: str = "") -> None:
    key = _item_key(url)
    with _monitor_lock:
        if key in _login_items:
            return
        _login_items[key] = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M")
    print(f"  [예약창] {name or key} — 비로그인으로는 안 열리는 팝업. 다음부터 로그인 계정으로 확인",
          flush=True)


def sync_login_items(monitors: list, alerted: dict) -> None:
    """팝업별 로그인 필요 여부를 상태 파일과 맞춘다 (메인 스레드, 회차마다).

    상태 파일 → 메모리는 재시작 직후 복원용이고, 메모리 → 상태 파일은 워커가 새로
    배운 팝업을 남기는 용도다. 항목별 키({id}:...)는 회차마다 정리돼 지워지므로
    따로 둔다.
    """
    saved = alerted.get(LOGIN_ITEMS_KEY)
    forced = {_item_key(m["url"]) for m in monitors if m.get("login") and m.get("url")}
    with _monitor_lock:
        if isinstance(saved, dict):
            for k, v in saved.items():
                _login_items.setdefault(k, v)
        _login_forced.clear()
        _login_forced.update(forced)
        merged = dict(_login_items)
    if merged and merged != saved:
        alerted[LOGIN_ITEMS_KEY] = merged
MONITOR_ACCOUNT_BENCH_MIN = _env_num("MONITOR_ACCOUNT_BENCH_MIN", 60)
_RATE_LIMIT_PAGE_TEXT = ("과다한 요청",)
_monitor_lock = threading.Lock()
_monitor_rr = 0                          # 다음에 쓸 계정 차례
_monitor_bench: dict[str, float] = {}    # 아이디 → 다시 써도 되는 시각(monotonic)


def _legacy_cookies() -> list:
    cookies = []
    for part in os.environ.get("NAVER_COOKIES", "").strip().split(";"):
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


def _monitor_accounts() -> list:
    """감시에 쓸 [(아이디, 쿠키 목록)]. 묶음이 없으면 NAVER_COOKIES 하나."""
    from auto_book import _bundle_accounts, _parse_cookies
    bundle = _bundle_accounts()
    if bundle:
        def names(var):
            return {x.strip() for x in os.environ.get(var, "").split(",") if x.strip()}
        allow, deny = names("MONITOR_ACCOUNTS"), names("MONITOR_ACCOUNTS_EXCLUDE")
        # 제외는 엄격하게 지킨다 — 남는 계정이 없어도 제외 계정으로 되돌아가지 않는다
        usable = [(name, c) for _, c, name in bundle if name not in deny]
        # 이름을 잘못 적어 하나도 안 맞으면 로그인 없이 보는 것보다 전체를 쓰는 게 낫다
        picked = [(name, c) for name, c in usable if name in allow] or usable
        return [(name, _parse_cookies(c)) for name, c in picked]
    cookies = _legacy_cookies()
    return [("NAVER_COOKIES", cookies)] if cookies else []


def _pick_monitor_account(anon: bool | None = None) -> tuple[str, list] | None:
    """다음 차례 계정 (아이디, 쿠키). 쉬는 계정은 건너뛴다.

    비로그인("", [])이 켜져 있으면 비로그인만 쓴다 (쉬는 중이면 None). 아니면 계정을
    돌려 쓰고, 계정이 아예 없으면 ("", []), 전부 쉬는 중이면 None.
    """
    global _monitor_rr
    if anon is None:
        anon = os.environ.get("MONITOR_ANON", "1").strip() != "0"
    if anon:
        # 비로그인이 쉬는 동안에도 계정으로 넘기지 않는다 (계정 정지 위험)
        return ("", []) if _monitor_bench.get("", 0) <= time.monotonic() else None
    accounts = _monitor_accounts()
    if not accounts:
        return None if anon else ("", [])
    now = time.monotonic()
    with _monitor_lock:
        for k in range(len(accounts)):
            name, cookies = accounts[(_monitor_rr + k) % len(accounts)]
            if _monitor_bench.get(name, 0) <= now:
                _monitor_rr = (_monitor_rr + k + 1) % len(accounts)
                return name, cookies
    return None


# 접속 제한 알림. 한 번 막힌 계정(비로그인 포함)은 다시 정상으로 열릴 때까지 한 번만
# 알린다 — 60분 쉬고 다시 막혀도 또 보내지 않는다. 워커 스레드가 쌓고 메인 루프가 보낸다.
_block_notified: set[str] = set()
_block_notices: list[tuple[str, str]] = []   # (제목, 본문)


def _bench_monitor_account(name: str, why: str = "접속 제한(과다한 요청)") -> None:
    with _monitor_lock:
        _monitor_bench[name] = time.monotonic() + MONITOR_ACCOUNT_BENCH_MIN * 60
        if not name:
            # 비로그인 제한은 IP 단위일 가능성이 커서, 메인 루프가 새 실행(새 러너 =
            # 대개 새 IP)으로 넘어갈지 정한다. 알림도 거기서 보낸다 (decide_anon_restart).
            global _anon_block_pending
            _anon_block_pending = True
        elif name not in _block_notified:
            _block_notified.add(name)
            _block_notices.append((
                f"⛔ 네이버 접속 제한 — 계정 {name}",
                f"예약창 확인 중 '과다한 요청' 제한 페이지를 만났다. "
                f"{MONITOR_ACCOUNT_BENCH_MIN:g}분 동안 계정 {name} 확인을 멈춘다 "
                f"(로그인 필요 팝업은 다른 감시 계정으로 확인). 계정 단위 제한이라 "
                f"새 실행(IP 변경)으로는 안 풀린다. 자리 감시(API)는 계속 돈다. "
                f"풀릴 때까지 이 알림은 다시 보내지 않는다."))
    print(f"  [경고] 감시 계정 {name or '비로그인'} {why} → "
          f"{MONITOR_ACCOUNT_BENCH_MIN:g}분 동안 빼고 다른 계정으로 확인", flush=True)


# 비로그인 제한 → 새 실행으로 IP 바꾸기. 같은 러너에서 60분 쉬는 대신 이번 실행을
# 끝내고 다음 실행(새 러너)에 맡긴다. 새로 띄워도 계속 막히면(IP 문제가 아니면)
# 끝없이 재시작하지 않도록, 최근 60분 안에 ANON_RESTART_MAX번 넘겼으면 그냥 쉰다.
# 재시작 기록은 상태 파일에 남겨 실행을 넘어간다.
ANON_RESTART = os.environ.get("ANON_RESTART", "1").strip() != "0"
ANON_RESTART_MAX = int(_env_num("ANON_RESTART_MAX", 2))
ANON_RESTART_KEY = "gate:anon_restarts"   # [{"at": ISO, "ip": 러너 IP}, ...]
_anon_block_pending = False
_runner_ip = ""


def runner_ip() -> str:
    """러너의 바깥 IP. 새 실행에서 IP가 정말 바뀌는지 로그로 확인하려고 남긴다."""
    global _runner_ip
    if not _runner_ip:
        try:
            _runner_ip = requests.get("https://api.ipify.org", timeout=5).text.strip()[:45]
        except Exception:
            _runner_ip = "?"
    return _runner_ip


def decide_anon_restart(alerted: dict) -> bool:
    """이번 회차에 비로그인이 막혔으면 새 실행으로 넘길지 정한다 (메인 스레드).

    True면 호출한 쪽이 상태를 저장하고 루프를 끝낸다 — 워크플로가 다음 실행을 띄운다.
    """
    global _anon_block_pending
    with _monitor_lock:
        if not _anon_block_pending:
            return False
        _anon_block_pending = False
    kst = timezone(timedelta(hours=9))
    now = datetime.now(kst)
    recent = []
    for r in alerted.get(ANON_RESTART_KEY) or []:
        try:
            if now - datetime.fromisoformat(r["at"]) < timedelta(minutes=60):
                recent.append(r)
        except (KeyError, TypeError, ValueError):
            pass
    ip = runner_ip()
    trail = " → ".join([r.get("ip", "?") for r in recent] + [ip])
    first = not recent and "" not in _block_notified
    if ANON_RESTART and len(recent) < ANON_RESTART_MAX:
        alerted[ANON_RESTART_KEY] = recent + [{"at": now.isoformat(timespec="seconds"), "ip": ip}]
        print(f"  [예약창] 비로그인 접속 제한 (IP {ip}) → 이번 실행을 끝내고 새 실행(새 IP)으로 "
              f"넘긴다 ({len(recent) + 1}/{ANON_RESTART_MAX})", flush=True)
        if first:
            _block_notices.append((
                "⛔ 네이버 접속 제한 — 비로그인",
                f"예약창 확인(비로그인) 중 '과다한 요청' 제한 페이지를 만났다 (IP {ip}). "
                f"새 실행으로 IP를 바꿔 다시 확인한다. 자리 감시(API)는 계속 돈다. "
                f"새로 띄워도 계속 막히면 그때 한 번 더 알린다."))
        return True
    with _monitor_lock:
        notify = "" not in _block_notified
        _block_notified.add("")
    alerted[ANON_RESTART_KEY] = recent
    print(f"  [예약창] 비로그인 접속 제한 — 새 실행 {len(recent)}번에도 계속 막힘 (IP {trail}) "
          f"→ {MONITOR_ACCOUNT_BENCH_MIN:g}분 쉼", flush=True)
    if notify:
        _block_notices.append((
            "⛔ 네이버 접속 제한 — 비로그인 (IP 바꿔도 막힘)" if recent else "⛔ 네이버 접속 제한 — 비로그인",
            f"예약창 확인(비로그인)이 계속 '과다한 요청'으로 막힌다 (IP {trail}). "
            f"{MONITOR_ACCOUNT_BENCH_MIN:g}분 동안 비로그인 확인을 멈춘다 — 그동안 예약창 "
            f"상태는 직전 값으로 두고 계정으로 넘기지 않는다. 자리 감시(API)는 계속 돈다."))
    return False


def _clear_block(name: str) -> None:
    """그 계정으로 정상 페이지를 봤다 — 다음 제한 때 다시 알린다."""
    with _monitor_lock:
        _block_notified.discard(name)


def flush_block_notices(ntfy_topic: str) -> None:
    """쌓인 접속 제한 알림을 보낸다 (메인 스레드)."""
    with _monitor_lock:
        notices = list(_block_notices)
        _block_notices.clear()
    for title, body in notices:
        print(f"  {title}", flush=True)
        if ntfy_topic:
            send_ntfy(ntfy_topic, title, body, "https://github.com/DuckOnDesk/naver-booking-monitor/actions")


def naver_cookies() -> list:
    """예약창 확인용 로그인 쿠키(playwright 컨텍스트용 목록).

    예전에는 로그인 쿠키가 없으면 네이버가 예약 페이지를 로그인 화면으로 돌려
    보냈다 (2026-10-22 진단에서는 비로그인도 그대로 열렸다). 진단 스크립트가
    로그인 조건으로도 볼 수 있게 따로 뺐다.
    COOKIES_BUNDLE_JSON(naver_sync 쿠키 묶음)이 있으면 그 계정들을 돌아가며 쓴다.
    진단용이라 늘 로그인 계정을 준다 (비로그인 우선은 _playwright_check에서만).
    """
    picked = _pick_monitor_account(anon=False)
    return picked[1] if picked else []


# 열린 예약 페이지에만 뜨는 문구. 실측(2026-11-30): "날짜와 회차를 선택해 주세요",
# "12. 1(화) 회차를 선택해 주세요", "1매 예약 가능". 닫힌 업체 페이지·/error/·로딩 중
# 화면에는 없다.
_OPEN_MARKERS = re.compile(r"(날짜|회차|시간|옵션|수량)[^.]{0,12}?선택해\s?주세요|\d+\s?매 예약 가능")
# 열림 표시가 안 보일 때 load 뒤로 더 지켜보는 시간(초). 늦게 오는 리다이렉트도 잡는다.
GATE_OPEN_WAIT_SEC = _env_num("GATE_OPEN_WAIT_SEC", 6)


def _open_marker(visible_text: str) -> str:
    m = _OPEN_MARKERS.search(visible_text)
    return m.group(0) if m else ""


def _closed_reason(page, final_url: str, visible_text: str, item_path: str | None) -> str:
    """닫힘 표시가 있으면 사유, 없으면 빈 문자열."""
    ended = f"{ENDED_MARK} " if _ENDED_RE.search(visible_text) else ""
    for pat in _CLOSED_URL_PATTERNS:
        if pat in final_url:
            # type=... 을 사유에 함께 남긴다. 본문을 못 읽는 회차에도
            # 로그만 보고 어떤 닫힘인지 구분할 수 있어야 한다
            # (2026-09-18 쿠팡: type=InvalidBusiness → 4시간 뒤 정상 복구).
            m = re.search(r"[?&](type=[A-Za-z]+)", final_url)
            label = f"{pat} {m.group(1)}" if m else pat
            return f"{ended}URL 리다이렉트: {label}{_page_note(page)}"
    if item_path and item_path not in final_url:
        return f"{ended}URL 리다이렉트: 상품 페이지({item_path}) 이탈{_page_note(page)}"
    for pat in _CLOSED_TEXT_PATTERNS:
        if pat in visible_text:
            return f"{ended}페이지 텍스트: {pat}"
    return ""


def _playwright_check(url: str) -> tuple[bool | None, str]:
    """(is_closed, reason) 반환. URL/텍스트 기반으로 예약창 닫힘 감지.

    페이지를 못 읽었으면(타임아웃 등) is_closed는 None(판단 불가)이다. 예전에는
    '열림'으로 돌려줘서, 닫혀 있던 항목이 로딩 타임아웃 한 번에 "✅ 예약창 열림
    (방금 전환됨)" 알림을 냈다 (2026-09-28 아이쁘: Page.goto 15초 타임아웃).
    """
    item_match = re.search(r"/items/\d+", url)
    item_path = item_match.group(0) if item_match else None
    context = None
    try:
        browser = _browser_get()
        # 컨텍스트는 매번 새로 만든다. 재사용하면 이전 페이지의 URL·쿠키가 남아
        # 리다이렉트 판정이 오염된다.
        # 로캘을 안 주면 러너 기본값(영어) 페이지가 와서 _CLOSED_TEXT_PATTERNS가
        # 하나도 안 맞는다 — 텍스트 기반 닫힘 판정이 통째로 죽어 있었다.
        login_only = _needs_login(url)
        picked = _pick_monitor_account(anon=False if login_only else None)
        if login_only and picked == ("", []):
            return None, "로그인 필요 팝업인데 쓸 감시 계정이 없음"
        if picked is None:
            return None, ("감시 계정 전부 접속 제한으로 쉬는 중" if _needs_login(url)
                          else "비로그인 접속 제한으로 쉬는 중 (계정으로 넘기지 않음)")
        acct, cookies = picked
        context = browser.new_context(locale="ko-KR")
        if cookies:
            context.add_cookies(cookies)
        page = context.new_page()
        page.goto(url, wait_until="load", timeout=15000)
        page.wait_for_timeout(2000)
        # '닫힘 표시가 없으면 열림'으로 보던 판정을 '열림 표시가 보여야 열림'으로 바꿨다.
        # 페이지가 덜 떴거나 /error/ 리다이렉트가 늦게 오는 순간에 읽으면 닫힘 표시가
        # 하나도 없어 열림이 됐다 — 2026-11-30 네스프레소: 10:41부터 InvalidBusiness로
        # 닫혀 있다가 15:01 한 번만 '열림'(사유 없음)으로 읽혀 🎉가 나갔고, 15:05 재확인에서
        # 다시 InvalidBusiness. 그래서 열림 표시(회차 선택 등)가 두 번 연속 보일 때까지
        # 조금 더 지켜보고, 끝내 안 보이면 열림이 아니라 '모름'(직전 상태 유지)으로 둔다.
        deadline = time.monotonic() + GATE_OPEN_WAIT_SEC
        seen_open = 0
        while True:
            final_url = page.url
            visible_text = " ".join(page.inner_text("body").split())
            # 접속 제한 페이지는 상품 페이지가 아니라서 아래 '상품 페이지 이탈'로 닫힘이
            # 됐고, 닫힘은 30초마다 다시 보니 제한이 풀릴 틈이 없었다. 모름으로 돌린다.
            if any(p in visible_text for p in _RATE_LIMIT_PAGE_TEXT):
                _bench_monitor_account(acct)
                return None, f"접속 제한 페이지(과다한 요청, 계정 {acct or '비로그인'})"
            if not acct and ("nid.naver.com" in final_url
                             or any(p in visible_text for p in _LOGIN_PAGE_TEXT)):
                # 로그인해야 열리는 팝업이다 — 닫힘이 아니다. 기억해 두고 이 팝업만
                # 계정으로 본다 (워커는 모름이면 10초 뒤 다시 본다).
                _clear_block(acct)
                _mark_login_item(url)
                return None, "비로그인 → 로그인 화면 (로그인 필요 팝업으로 기록)"
            closed_reason = _closed_reason(page, final_url, visible_text, item_path)
            if closed_reason:
                _clear_block(acct)
                return True, closed_reason
            marker = _open_marker(visible_text)
            seen_open = seen_open + 1 if marker else 0
            if seen_open >= 2:
                _clear_block(acct)
                return False, f"열림 표시: {marker}"
            if time.monotonic() >= deadline:
                break
            page.wait_for_timeout(500)
        _clear_block(acct)
        if seen_open:
            return False, f"열림 표시: {marker}"
        note = f'{_NOTE_SEP}"{visible_text[:80]}"' if visible_text else ""
        print(f"  [예약창] 열림 표시도 닫힘 표시도 없음 → 판단 불가(직전 상태 유지){note}",
              flush=True)
        return None, f"열림 표시 없음 (로딩 중이거나 처음 보는 화면){note}"
    except Exception as exc:
        print(f"  [경고] playwright 확인 실패 → 판단 불가(직전 상태 유지): {exc}", flush=True)
        # 페이지 하나가 느린 것과 브라우저가 죽은 것은 다르다. 연결이 끊겼을 때만
        # 인스턴스를 버려서, 단발 타임아웃 때문에 매번 재기동하지 않도록 한다.
        try:
            if _pw_browser is not None and not _pw_browser.is_connected():
                _browser_close()
        except Exception:
            _browser_close()
        return None, _exc_label(exc)
    finally:
        try:
            if context is not None:
                context.close()
        except Exception:
            pass


# ── 예약창 확인(브라우저) 정책 ──────────────────────────────────────────
# 예약창 열림/닫힘 확인은 항목당 4초가 넘는다(고정비 실측 4.07초 + 페이지 로드).
# 항목이 8개면 한 회차의 절반 이상을 여기에 쓴다. 그런데 이 값이 실제로 필요한
# 순간은 "알릴 자리가 있을 때"뿐이다. 자리가 없으면 🎉로도 🔒로도 알릴 게 없다.
# 그래서 자리를 찾기 전에는 브라우저를 켜지 않는다 (UrlGate).
# 닫힘은 한 번 잡히면 그대로 확정한다. 예전에는 오탐을 걱정해 2회 연속이어야
# 확정했는데, 확정 전 구간이 '열림'으로 취급되는 바람에 닫힌 예약창에 🎉 알림과
# 자동예약이 나갔다 (2026-08-17 QWER: /error/ 리다이렉트를 잡고도 같은 초에
# "예약 가능" 알림). 잘못 닫힘으로 본 항목은 다음 회차 확인에서 곧바로 풀린다.
# 열려 있는 것으로 확인된 항목을 다시 확인하기까지의 간격(초).
URL_RECHECK_SEC = _env_num("URL_RECHECK_SEC", 300)

_url_checked_at: dict[str, float] = {}   # item_id → 마지막 확인 시각(monotonic)
_url_checks_done = 0                     # 이번 회차에 실제로 브라우저를 켠 횟수
_url_skips: dict[str, int] = {}          # 이번 회차에 건너뛴 사유별 건수


def _note_url_skip(reason: str) -> None:
    _url_skips[reason] = _url_skips.get(reason, 0) + 1


class UrlGate:
    """예약창 열림/닫힘을 '필요해질 때만' 확인하는 게이트.

    자리 판정은 API로만 하고, 브라우저는 그 결과에 라벨을 붙이는 용도다.
    따라서 자리를 찾기 전에는 켤 이유가 없다. 첫 자리를 만났을 때 한 번 확인해
    그 회차 내내 재사용한다.

      - 자리 없음         → 확인하지 않음 (예약창 상태는 '모름'으로 남는다)
      - 자리 있고 닫힘    → 매 회차 확인 (열리는 순간을 놓치지 않기 위해)
      - 자리 있고 열림    → URL_RECHECK_SEC(기본 5분)마다
      - 예매 기한 종료    → GATE_ENDED_RECHECK_SEC(기본 10분)마다
      - 자동예약 직전     → 주기와 무관하게 확인 (verify_open)

    닫힘은 한 번 잡히면 그 회차에서 바로 확정한다. 판정을 다음 회차로 미루면 그
    사이가 '열림'으로 취급돼, 닫힌 예약창에 🎉 알림과 자동예약이 나간다.

    닫힘/열림 상태는 종전처럼 alerted에 남아 프로세스 재시작을 넘어간다.
    """

    def __init__(self, item: dict, item_id: str, url: str, name: str,
                 alerted: dict, ntfy_topic: str, now_str: str):
        self.item, self.item_id, self.url, self.name = item, item_id, url, name
        self.alerted, self.ntfy_topic, self.now_str = alerted, ntfy_topic, now_str
        self.closed_key = f"{item_id}:url_closed"
        self.checked = False          # 이번 회차에 브라우저를 켰는지
        self.consulted = False        # 이번 회차에 상태를 물어보기는 했는지(=자리를 찾았는지)
        self._closed = bool(alerted.get(self.closed_key))

    @property
    def known_closed(self) -> bool:
        """마지막으로 알던 상태. 브라우저를 켜지 않는다 (스윕 게이트용)."""
        return self._closed

    @property
    def closed(self) -> bool:
        """지금 닫혀 있는가. 필요하면 여기서 브라우저를 켠다."""
        self._ensure(seats=True)        # 자리를 찾았을 때만 묻는다
        return self._closed

    @property
    def ended(self) -> bool:
        """닫힌 이유가 예매 기한 종료인가 (마지막 확인 기준, 브라우저를 켜지 않는다)."""
        return self._closed and self.alerted.get(self.closed_key) == "ended"

    def _seats_left(self) -> int | None:
        """자리 확인 루프의 마지막 재고 스냅샷 기준 남은 자리 수 (오늘 이후 날짜만).

        스냅샷이 하나도 없으면 None (모름 — 자리 없음으로 단정하지 않는다).
        """
        today = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
        prefix, found, left = f"{self.item_id}:", False, 0
        for k, v in self.alerted.items():
            if not (k.startswith(prefix) and k.endswith(STOCK_KEY_SUFFIX)):
                continue
            datekey = k[len(prefix):-len(STOCK_KEY_SUFFIX)]
            if datekey < today or not isinstance(v, dict):
                continue
            found = True
            for pair in v.values():
                try:
                    left += max(0, int(pair[0]) - int(pair[1]))
                except (TypeError, ValueError, IndexError):
                    pass
        return left if found else None

    def verify_open(self) -> bool:
        """자동예약 직전 확인. 이번 회차에 아직 안 봤으면 주기를 무시하고 지금 본다.

        백그라운드 워커가 돌고 있어도 여기만은 기다려서라도 지금 상태를 본다.
        닫힌 페이지에 대고 예약을 거는 게 가장 큰 손해라서다.
        """
        if not self.checked:
            self._run_check(seats=True)
        return not self._closed

    def probe(self, note: str = "") -> bool:
        """자리가 없어도 상태를 봐야 할 때. 반환값은 '지금 닫혀 있는가'.

        자리가 사라진 회차에서 쓴다. 매진 상태에서 예약창이 열리는 순간이 곧 취소표가
        나오기 시작하는 순간인데, 그 전환이 자리 소멸과 같은 회차에 겹치면 종전 규칙
        ("자리 없으면 확인 생략")으로는 통째로 놓쳤다 — 2026-08-31 하겐다즈: 13:25에
        마지막 자리가 팔리며 확인이 멈춰, 13:35에 열린 예약창을 다음 자리가 난 13:48에야
        알았다 (예약창 열림 알림이 13분 이상 늦었다).

        note를 주면 닫힘→열림 전환 알림 제목에 그 사유가 붙는다.
        """
        if _gate_worker is not None:
            # 결과는 기다리지 않는다. 워커가 확인하면 다음 항목 경계에서 반영되고,
            # 열림 전환이면 그 항목을 곧바로 다시 확인한다.
            self.consulted = True
            _gate_worker.watch(self.item, self.item_id, self.url, self.ntfy_topic, self._closed,
                               self.ended)
            if not self.ended:      # 기한이 끝난 항목은 주기(GATE_ENDED_RECHECK_SEC)대로만
                _gate_worker.request(self.item_id, note)
            return self._closed
        self._ensure(note, seats=False)  # 자리가 사라진 회차에서만 부른다
        return self._closed

    def _ensure(self, note: str = "", seats: bool | None = None) -> None:
        self.consulted = True
        if self.checked:
            return
        if _gate_worker is not None:
            # 상태 확인은 백그라운드 워커가 맡는다. 여기서는 관심만 등록하고 마지막
            # 상태를 쓴다 — 닫힘은 GATE_CLOSED_RECHECK_SEC, 열림은 URL_RECHECK_SEC마다
            # 워커가 다시 본다. 다만 '열림'은 URL_RECHECK_SEC 안에 확인한 것만 믿는다.
            # 워커는 자리가 있는 동안만 항목을 보므로, 자리가 없던 사이의 열림 기록은
            # 몇 시간 묵었을 수 있다 — 2026-10-01 리베르: 16:07에 본 '열림'을 믿고
            # 18:19에 🎉를 보냈는데 7초 뒤 워커가 닫힘을 잡았다. 그런 항목은
            # 종전처럼 기다려서 확인한다.
            _gate_worker.watch(self.item, self.item_id, self.url, self.ntfy_topic, self._closed,
                               self.ended)
            last = _url_checked_at.get(self.item_id)
            fresh_open = last is not None and (time.monotonic() - last) < URL_RECHECK_SEC
            if self._closed or fresh_open:
                _note_url_skip("백그라운드")
                return
            self._run_check(note, seats)
            return
        # 닫혀 있으면 매 회차 본다. 열려 있는 항목만 주기를 둔다 — 열림→닫힘은
        # 늦게 알아도 손해가 작지만, 닫힘→열림은 오픈 순간이라 늦으면 그대로 놓친다.
        last = _url_checked_at.get(self.item_id)
        if self._closed:
            # 예매 기한이 끝난 항목만 예외 — 다시 열릴 일이 거의 없어 주기를 둔다
            if self.ended and last is not None and (time.monotonic() - last) < GATE_ENDED_RECHECK_SEC:
                _note_url_skip("기한 종료 주기 대기")
                return
            self._run_check(note, seats)
            return
        if last is not None and (time.monotonic() - last) < URL_RECHECK_SEC:
            _note_url_skip("주기 대기")
            return
        self._run_check(note, seats)

    def _run_check(self, note: str = "", seats: bool | None = None) -> None:
        global _url_checks_done
        started = time.monotonic()
        raw_closed, reason = browser_check(self.url)
        self.checked = True
        _url_checks_done += 1
        self._apply(raw_closed, reason, note, started, seats)

    def _apply(self, raw_closed: bool | None, reason: str, note: str = "",
               started: float | None = None, seats: bool | None = None) -> None:
        """확인 결과를 상태·로그·알림에 반영한다. 반드시 메인 스레드에서 부른다.

        seats는 지금 잡을 자리가 있는지 (열림 알림 문구용). None이면 자리 확인
        루프가 남긴 마지막 재고 스냅샷으로 판단한다 (워커 결과).

        started는 확인을 시작한 시각. 더 나중에 시작한 확인이 이미 반영돼 있으면
        이 결과는 옛 것이므로 버린다 (워커 결과와 직접 확인이 엇갈릴 때).
        """
        last = _url_checked_at.get(self.item_id)
        if started is not None and last is not None and started < last:
            return
        alerted, name, now_str = self.alerted, self.name, self.now_str
        if raw_closed is None:
            # 페이지를 못 읽은 회차. 열림/닫힘 어느 쪽으로도 바꾸지 않고 직전 상태를
            # 그대로 쓴다. 확인 시각도 남기지 않아 다음 회차에 곧바로 다시 본다.
            log_state(f"{self.item_id}:status",
                      f"❔ {name} — 예약창 확인 실패, 직전 상태"
                      f"({'닫힘' if self._closed else '열림'}) 유지 ({reason})",
                      sig="확인실패", now_str=now_str)
            return
        _url_checked_at[self.item_id] = started if started is not None else time.monotonic()

        was_closed = self._closed
        self._closed = raw_closed
        if raw_closed != was_closed:
            # 전환된 회차에만 남긴다. 닫힌 동안에는 매 회차 확인이 도는데,
            # 그때마다 기록하면 이력이 같은 줄로 뒤덮인다.
            record_history("gate", self.item_id, name,
                           open=not raw_closed, reason=reason or "")

        if self._closed:
            item_prefix = f"{self.item_id}:"
            # 재고 스냅샷(:stock)은 남긴다. 이 purge는 닫혀 있는 동안 매 회차 도는데,
            # 같이 지우면 비교 대상이 매번 사라져 닫힌 상태에서는 재고 변경을 영영
            # 못 잡는다 (2026-09-08 하겐다즈가 바로 그 구간이었다).
            purge_item_keys(alerted, item_prefix,
                            keep=(self.closed_key,),
                            keep_suffix=(":closed", STOCK_KEY_SUFFIX, SCOPE_KEY_SUFFIX,
                                         STOCK_AT_SUFFIX))
            # 예매 기한이 끝난 닫힘은 값으로 구분해 둔다 (알림 문구용, 재시작을 넘어간다)
            alerted[self.closed_key] = "ended" if reason.startswith(ENDED_MARK) else 1
            # 서명에서는 페이지 본문을 뗀다. 본문이 회차마다 조금씩 달라지면
            # (시각·세션값 등) 같은 '닫힘' 상태가 매 회차 새 상태로 잡혀,
            # 60분 간격이어야 할 줄이 60초마다 찍힌다.
            log_state(f"{self.item_id}:status", f"🔒 {name} — 예약창 닫힘 ({reason})",
                      sig=f"닫힘:{reason.split(_NOTE_SEP, 1)[0]}", now_str=now_str)
        elif self.closed_key in alerted:
            alerted.pop(self.closed_key)
            item_prefix = f"{self.item_id}:"
            for k in list(alerted.keys()):
                if k.startswith(item_prefix) and k.endswith(":closed"):
                    # 닫힌 동안 🔒로 알린 자리도 열리는 순간 다시 알린다. 예약창이
                    # 열렸다는 건 그 자리를 이제 실제로 잡을 수 있다는 뜻이라,
                    # "이미 본 자리"라는 이유로 넘기면 정작 잡을 수 있게 된 순간을
                    # 알려 주지 않는 꼴이 된다. 상태를 지워 다음 판정이 처음 보는
                    # 자리처럼 돌게 한다 (예전에는 일반 키로 옮겨 재알림을 막았다).
                    alerted.pop(k)
            label = f" ({note})" if note else ""
            # 예약창만 열리고 자리는 없는 경우가 있다 (열리자마자 다 나갔거나 아직 안
            # 풀린 경우). 같은 문구로 알리면 들어가 봐도 잡을 게 없으니 구분해 준다.
            left = self._seats_left() if seats is None else None
            no_seats = seats is False or (seats is None and left == 0)
            if no_seats:
                title = f"✅ {name} 예약창 열림{label} · 지금은 자리 없음"
                body = "예약창은 열렸지만 지금 남은 자리가 없습니다. 자리가 나면 다시 알려드릴게요."
            else:
                title = f"✅ {name} 예약창 열림{label}"
                body = ("예약창이 열렸습니다. 직접 확인해보세요!"
                        + (f" (남은 자리 {left}개)" if left else ""))
            print(f"[{now_str}] ✅ {name} — 예약창 열림 (방금 전환됨){label}"
                  + (" · 자리 없음" if no_seats else ""), flush=True)
            if self.ntfy_topic:
                send_ntfy(self.ntfy_topic, title, body, self.url)
            _log_state[f"{self.item_id}:status"] = ("열림", time.monotonic())
        else:
            log_state(f"{self.item_id}:status", f"✅ {name} — 예약창 열림",
                      sig="열림", now_str=now_str)


# ── 예약창 확인 백그라운드 워커 ────────────────────────────────────────
# 자리 확인 루프(API)와 예약창 확인(브라우저)을 나눈다. 브라우저 확인은 한 번에
# 4~17초라, 자리 있고 닫힌 항목이 여럿이면 회차가 4분 넘게 늘었다 (2026-09-29).
# 워커 스레드가 브라우저를 혼자 쥐고 관심 항목을 회차와 무관하게 돌며 확인하고,
# 결과는 큐로 넘긴다. 상태(alerted)·로그·알림 반영은 메인 스레드가 항목 사이와
# 대기 중에 한다 — alerted를 두 스레드가 같이 만지면 저장·커밋 도중에 dict가 바뀐다.
# 닫힌 항목을 다시 확인하기까지의 간격(초).
GATE_CLOSED_RECHECK_SEC = _env_num("GATE_CLOSED_RECHECK_SEC", 30)
# 예매 기한이 끝나 닫힌 항목(ENDED_MARK)의 재확인 간격(초). 다시 열릴 일이 거의 없는데
# 취소표가 API에 자리로 잡혀 '자리 있고 닫힘'이 계속된다 — 30초마다 보던 것이
# 2026-10-21 betty 접속 제한의 시작이었다 (넷플 잔치, 9시간 반 동안 시간당 120번).
GATE_ENDED_RECHECK_SEC = _env_num("GATE_ENDED_RECHECK_SEC", 600)


def _gate_gap(closed: bool, ended: bool) -> float:
    if closed:
        return GATE_ENDED_RECHECK_SEC if ended else GATE_CLOSED_RECHECK_SEC
    return URL_RECHECK_SEC
# 이 시간 동안 관심(자리 발견)이 없던 항목은 워커가 그만 본다.
GATE_WATCH_TTL_SEC = _env_num("GATE_WATCH_TTL_SEC", 600)
# 자동예약 직전 확인 등 기다리는 요청의 최대 대기(초).
GATE_SYNC_TIMEOUT_SEC = _env_num("GATE_SYNC_TIMEOUT_SEC", 60)


class GateWorker(threading.Thread):
    def __init__(self) -> None:
        super().__init__(name="gate-worker", daemon=True)
        self._cv = threading.Condition()
        self._watches: dict[str, dict] = {}     # item_id → {item, url, topic, closed, last, seen}
        self._urgent: deque = deque()           # (item_id|None, url, note, box|None)
        self._results: list = []                # (item_id, raw_closed, reason, note, started)
        self._stopping = False

    # ── 메인 스레드에서 부르는 쪽 ──
    def watch(self, item: dict, item_id: str, url: str, topic: str, closed: bool,
              ended: bool = False) -> None:
        with self._cv:
            w = self._watches.get(item_id)
            if w is None:
                w = self._watches[item_id] = {"last": _url_checked_at.get(item_id, 0.0),
                                              "closed": closed, "ended": ended}
                self._cv.notify()
            w.update(item=item, url=url, topic=topic, seen=time.monotonic())

    def request(self, item_id: str, note: str = "") -> None:
        """관심 항목을 차례를 당겨 한 번 확인한다 (기다리지 않는다)."""
        with self._cv:
            w = self._watches.get(item_id)
            if w is not None:
                self._urgent.append((item_id, w["url"], note, None))
                self._cv.notify()

    def check_now(self, url: str) -> tuple[bool | None, str]:
        """지금 확인하고 결과를 기다린다."""
        box: dict = {"ev": threading.Event()}
        with self._cv:
            self._urgent.appendleft((None, url, "", box))
            self._cv.notify()
        if not box["ev"].wait(GATE_SYNC_TIMEOUT_SEC):
            return None, f"예약창 확인 대기 {GATE_SYNC_TIMEOUT_SEC}초 초과"
        return box["res"]

    def drain(self) -> list:
        with self._cv:
            out, self._results = self._results, []
        return out

    def watch_info(self, item_id: str) -> dict | None:
        with self._cv:
            w = self._watches.get(item_id)
            return dict(w) if w else None

    def stop(self) -> None:
        with self._cv:
            self._stopping = True
            self._cv.notify()
        self.join(timeout=30)

    # ── 워커 스레드 ──
    def _next_task(self):
        """((item_id, url, note, box), 0) 또는 (None, 대기초). 락을 쥔 채로 부른다."""
        now = time.monotonic()
        if self._urgent:
            return self._urgent.popleft(), 0.0
        for iid in [i for i, w in self._watches.items() if now - w["seen"] > GATE_WATCH_TTL_SEC]:
            del self._watches[iid]
        best, best_due = None, None
        for iid, w in self._watches.items():
            due = w["last"] + _gate_gap(w["closed"], w.get("ended", False))
            if best_due is None or due < best_due:
                best, best_due = iid, due
        if best is None:
            return None, 5.0
        if best_due > now:
            return None, min(best_due - now, 5.0)
        return (best, self._watches[best]["url"], "", None), 0.0

    def run(self) -> None:
        try:
            while True:
                with self._cv:
                    if self._stopping:
                        return
                    task, wait = self._next_task()
                    if task is None:
                        self._cv.wait(wait)
                        continue
                item_id, url, note, box = task
                started = time.monotonic()
                try:
                    raw_closed, reason = _playwright_check(url)
                except Exception as exc:     # 워커가 죽으면 예약창 확인이 통째로 멎는다
                    raw_closed, reason = None, _exc_label(exc)
                with self._cv:
                    if box is not None:
                        box["res"] = (raw_closed, reason)
                        box["ev"].set()
                        continue
                    w = self._watches.get(item_id)
                    if w is not None:
                        # 못 읽었으면 주기를 다 기다리지 않고 10초 뒤 다시 본다
                        if raw_closed is None:
                            gap = _gate_gap(w["closed"], w.get("ended", False))
                            w["last"] = time.monotonic() - max(0, gap - 10)
                        else:
                            w["last"] = started
                            w["closed"] = raw_closed
                            w["ended"] = bool(raw_closed) and reason.startswith(ENDED_MARK)
                    self._results.append((item_id, raw_closed, reason, note, started))
        finally:
            _browser_close()


_gate_worker: GateWorker | None = None


def browser_check(url: str) -> tuple[bool | None, str]:
    """예약창 확인. 워커가 돌고 있으면 브라우저를 쥔 워커에게 맡기고 기다린다.

    playwright sync API는 만든 스레드에서만 써야 해서, 워커가 있는 동안 메인
    스레드가 직접 브라우저를 켜면 안 된다.
    """
    if _gate_worker is not None:
        return _gate_worker.check_now(url)
    return _playwright_check(url)


def drain_gate_results(alerted: dict) -> set[str]:
    """워커 결과를 상태에 반영한다 (메인 스레드). 닫힘→열림으로 바뀐 항목 id를 돌려준다."""
    if _gate_worker is None:
        return set()
    opened: set[str] = set()
    now_str = datetime.now(timezone(timedelta(hours=9))).strftime("%H:%M:%S")
    for item_id, raw_closed, reason, note, started in _gate_worker.drain():
        info = _gate_worker.watch_info(item_id)
        if info is None or "item" not in info:
            continue
        gate = UrlGate(info["item"], item_id, info["url"], info["item"].get("name", "?"),
                       alerted, info["topic"], now_str)
        was_closed = gate._closed
        gate._apply(raw_closed, reason, note, started)
        if was_closed and not gate._closed:
            opened.add(item_id)
    return opened


def start_gate_worker() -> GateWorker:
    global _gate_worker
    _gate_worker = GateWorker()
    _gate_worker.start()
    return _gate_worker


def stop_gate_worker() -> None:
    global _gate_worker
    w, _gate_worker = _gate_worker, None
    if w is not None:
        w.stop()


def log_url_check_summary() -> None:
    """이번 회차에 브라우저를 몇 번 켰고 몇 건을 건너뛰었는지 한 줄로.

    아무것도 안 찍힌 회차에서는 이 줄도 찍지 않는다 (통째로 침묵).
    """
    skipped = sum(_url_skips.values())
    if not _round_printed or not (_url_checks_done or skipped):
        return
    detail = ", ".join(f"{r} {n}" for r, n in sorted(_url_skips.items()))
    log_state("round:urlcheck",
              f"  → 예약창 확인 {_url_checks_done}건 / 생략 {skipped}건"
              + (f" ({detail})" if detail else ""), stamp=False)


def _playwright_final_url(url: str) -> str:
    """하위 호환용. 예약창 닫힘이면 '/error/' 포함 문자열 반환."""
    is_closed, _ = browser_check(url)
    return "/error/" if is_closed else url


def check_booking_accessible(url: str) -> bool:
    """예약 URL 접근 가능 여부. True = 열림."""
    is_closed, _ = browser_check(url)
    return not is_closed


def check_all(monitors: list, ntfy_topic: str, alerted: dict,
              watcher: "NewItemWatcher | None" = None, publish=None) -> None:
    """publish: 새로 등록된 항목의 첫 재고를 기록하면 부르는 콜백 (재고 페이지 즉시 반영용).

    테스트가 check_all을 직접 부르므로 기본은 None이다. 여기서 바로 커밋하면 테스트가
    실제 저장소에 푸시한다.
    """
    now_kst = datetime.now(timezone(timedelta(hours=9)))
    now_str = now_kst.strftime("%H:%M:%S")
    today_str = now_kst.strftime("%Y-%m-%d")
    active = [m for m in monitors if m.get("enabled", True)]
    base_ntfy_topic = ntfy_topic    # 항목별 mute가 이 값을 갈아 끼운다 (아래 루프)

    try:
        sched_cache = json.loads(SCHEDULE_CACHE_FILE.read_text(encoding="utf-8")) if SCHEDULE_CACHE_FILE.exists() else {}
    except Exception:
        sched_cache = {}

    global _log_skipped, _url_checks_done, _round_printed
    _log_skipped = 0
    _url_checks_done = 0
    _round_printed = False      # 이 회차에 뭐라도 찍혔는지 (조용한 회차 판정용)
    _url_skips.clear()
    _slot_cache.clear()     # 지난 회차에 받아 두고 안 쓴 슬롯은 묵은 값이다

    _pruned_dates: list[tuple[str, str]] = []
    _reprobed_this_round = 0  # 이번 회차에 TTL 만료로 재탐색한 항목 수
    prune_stock_records(alerted, today_str)
    reprobe_reqs = load_reprobe_requests()  # 웹앱의 "운영 기간 초기화" 요청

    pending = list(active)
    by_id = {m.get("id", m.get("name", "")): m for m in active}
    limit_mark = _naver_rate_limit_total  # 이 값보다 늘면 이번 회차에 속도 제한을 맞은 것
    limit_skipped: list[str] = []
    while pending:
        # 워커가 그새 확인한 예약창 상태를 반영한다. 닫힘→열림이면 그 항목을 바로
        # 다음 차례로 다시 본다 — 열린 순간의 🎉 자리 알림을 회차 끝까지 미루지 않도록.
        for oid in drain_gate_results(alerted):
            if oid in by_id:
                pending[:] = [by_id[oid]] + [m for m in pending if m is not by_id[oid]]
        # 회차 도중에 추가된 항목은 회차가 끝날 때까지 기다리지 않고 바로 다음 차례로 본다
        if watcher is not None:
            fresh = watcher.poll()
            if fresh:
                names = ", ".join(m.get("name", "?") for m in fresh)
                print(f"[{datetime.now(timezone(timedelta(hours=9))).strftime('%H:%M:%S')}] "
                      f"➕ 새 항목 감지: {names} — 바로 확인", flush=True)
                pending[:0] = fresh
        item = pending.pop(0)
        name = item.get("name", "?")
        url = item.get("url", "")
        # 이번 회차에 네이버가 속도 제한을 걸었으면 남은 네이버 항목은 조회하지 않는다.
        # 막힌 채로 항목마다 요청을 보내 봐야 전부 실패하고(항목당 2건 + 운영 기간
        # 재확인), 차단만 길어지며 로그가 오류로 덮인다 (2026-10-08 13:18 KST, 5개
        # 항목이 같은 초에 일제히 실패). 다음 회차에 다시 한 번 두드려 보고 풀렸으면
        # 평소대로 전 항목을 본다. 카카오는 다른 서버라 그대로 본다.
        if (RATE_LIMIT_SKIP_ROUND and _naver_rate_limit_total > limit_mark
                and item.get("type") != "kakao"):
            limit_skipped.append(name)
            continue
        # mute 항목은 알림만 끈다. 이 아래 알림은 하나도 빠짐없이 ntfy_topic이
        # 비었는지를 보고 나가므로(send_ntfy 호출부·UrlGate·send_stock_change),
        # 회차마다 항목에 맞는 주제를 끼워 주면 감시·로그·재고 추적은 그대로 돌면서
        # 알림만 멎는다. enabled=false와 달리 조회를 멈추지 않으므로 조용히 둔
        # 동안의 재고 변화도 로그와 스냅샷에 그대로 쌓인다.
        # 자동예약만 예외다 — 예약이 잡혔는지 실패했는지는 조용히 넘길 일이 아니라서
        # maybe_auto_book·sweep_auto_book_period에는 원래 주제를 그대로 넘긴다
        # (별도 워크플로로 도는 auto_book_worker.py도 mute를 보지 않는다).
        ntfy_topic = "" if item.get("mute") else base_ntfy_topic

        ab_cfg = _auto_book_cfg(item)
        if ab_cfg and ab_cfg["mode"] == "scheduled" and ab_cfg["start_at"]:
            start_at = _parse_dt(ab_cfg["start_at"])
            if start_at and now_kst < start_at:
                left_sec = (start_at - now_kst).total_seconds()
                if left_sec <= AUTO_BOOK_PREWAIT_LEAD_MIN * 60:
                    prewait_auto_book(item, item.get("id", name), ab_cfg, start_at,
                                      sched_cache, alerted)
                elif left_sec <= AUTO_BOOK_COOKIE_CHECK_LEAD_MIN * 60:
                    # 오픈 대기 실행이 뜨기 전 구간에서만 (그 뒤엔 대기 실행이 로그인을 직접 본다)
                    cookie_check_auto_book(item, item.get("id", name), ab_cfg, alerted)
                remain_min = int((start_at - now_kst).total_seconds() // 60)
                # 남은 시간은 매 회차 줄어드니 서명에서 뺀다 (상태는 '대기 중' 하나)
                log_state(f"{item.get('id', name)}:status",
                          f"⏸ {name} — 자동예약 시작 대기 중 "
                          f"({start_at.strftime('%m/%d %H:%M')}, {remain_min}분 남음, 탐색 보류)",
                          sig=f"ab_wait:{ab_cfg['start_at']}", now_str=now_str)
                continue

        if item.get("type") == "kakao":
            item_id = item.get("id", name)
            ticket_id = parse_kakao_url(url)
            if not ticket_id:
                print(f"[{now_str}] URL 파싱 실패 (카카오): {name}", flush=True)
                continue
            kakao_cookies = os.environ.get("KAKAO_COOKIES", "").strip()
            all_kakao = check_kakao_dates(ticket_id, item.get("target_dates", []), kakao_cookies)
            if all_kakao is None:
                print(f"[{now_str}] {name} — 카카오 API 실패", flush=True)
                continue

            closed_key = f"{item_id}:kakao_closed"
            item_prefix = f"{item_id}:"
            weekdays_k = ["월", "화", "수", "목", "금", "토", "일"]

            # available=true인 날짜가 하나도 없으면 예약창 닫힘
            sale_dates = [d for d in all_kakao if d.get("available")]
            if not sale_dates:
                log_state(f"{item_id}:status", f"🔒 {name} — 예약창 닫힘", now_str=now_str)
                purge_item_keys(alerted, item_prefix, keep=(closed_key,))
                alerted[closed_key] = 1
                continue

            # 예약창 열림 (이전에 닫혔다가 열린 경우 알림)
            if closed_key in alerted:
                alerted.pop(closed_key)
                print(f"[{now_str}] ✅ {name} — 예약창 열림 (방금 전환됨)", flush=True)
                if ntfy_topic:
                    send_ntfy(ntfy_topic, f"✅ {name} 예약창 열림", "예약창이 열렸습니다. 직접 확인해보세요!", url)
                _log_state[f"{item_id}:status"] = ("열림", time.monotonic())
            else:
                log_state(f"{item_id}:status", f"✅ {name} — 예약창 열림",
                          sig="열림", now_str=now_str)

            new_date_details = []
            current_available_set = set()
            for d in sale_dates:
                dk = d["date"]
                stock = d.get("stock") or 0
                dow = weekdays_k[date.fromisoformat(dk).weekday()]
                ds = f"{dk[5:]}({dow})"
                ak = f"{item_id}:{dk}"
                if stock > 0:
                    current_available_set.add(dk)
                    log_state(f"log:{ak}", f"🎉 {name} {ds} {stock}자리 (예약가능:{stock})", now_str=now_str)
                    if ak not in alerted:
                        new_date_details.append(f"{ds} {stock}자리")
                        alerted[ak] = stock
                else:
                    alerted.pop(ak, None)
                    log_state(f"log:{ak}", f"❌ {name} {ds} 매진 (예약가능:0)", now_str=now_str)

            for k in list(alerted.keys()):
                if (k.startswith(item_prefix) and k != closed_key
                        and not k.endswith(AUTO_BOOK_KEY_SUFFIXES)
                        and k[len(item_prefix):] not in current_available_set):
                    alerted.pop(k)

            if new_date_details and ntfy_topic:
                send_ntfy(ntfy_topic, f"🎉 {name} 예약 가능!", ", ".join(new_date_details), url)
            continue

        target_time_map: dict[str, tuple[str, str] | None] = {}
        for entry in item.get("target_dates", []):
            parts = entry.strip().split(" ", 1)
            d_part = parts[0]
            if len(parts) > 1:
                t_str = parts[1]
                if "-" in t_str[3:]:
                    t_from, t_to = t_str.split("-", 1)
                else:
                    t_from = t_to = t_str[:5]
                if d_part not in target_time_map:
                    target_time_map[d_part] = (t_from, t_to)
            else:
                if d_part not in target_time_map:
                    target_time_map[d_part] = None
        target_dates_only = list(target_time_map.keys())
        has_target_dates = bool(target_dates_only)

        parsed = parse_naver_url(url)
        if not parsed:
            print(f"[{now_str}] URL 파싱 실패: {name}", flush=True)
            continue

        cache_key   = f"{parsed['service_id']}_{parsed['biz_id']}_{parsed['item_id']}"
        cache_entry = sched_cache.get(cache_key, {})

        is_first_probe = not cache_entry
        # 웹앱에서 "운영 기간 초기화"를 누른 항목은 사용자가 결과를 기다리고 있으므로
        # TTL·회차당 건수 제한을 모두 무시하고 이번 회차에 바로 재탐색한다.
        forced = _reprobe_requested(cache_entry, reprobe_reqs.get(cache_key))
        # 캐시가 없거나 초기화 요청이면 즉시(기다림), TTL 경과면 백그라운드로
        # (회차당 최대 SCHEDULE_REPROBE_PER_ROUND건 걸고, 끝난 결과는 다음 차례에 반영)
        need_probe = is_first_probe or forced
        if forced and not is_first_probe:
            print(f"[{now_str}] ↻ {name} 운영 기간 초기화 요청 감지 — 즉시 재탐색", flush=True)
        if need_probe:
            _probe_futures.pop(cache_key, None)     # 진행 중인 백그라운드 결과는 버린다
            probed = probe_schedule_period(parsed)
        else:
            need_probe, probed = take_reprobe(cache_key)
            if (not need_probe and cache_key not in _probe_futures
                    and _reprobed_this_round < SCHEDULE_REPROBE_PER_ROUND
                    and _cache_entry_stale(cache_entry, now_kst)):
                submit_reprobe(cache_key, parsed)
                _reprobed_this_round += 1
        if need_probe:
            if probed:
                cache_entry_before = cache_entry
                probed = _merge_probed_period(cache_entry_before, probed)
                changed = _period_changed(cache_entry_before, probed)
                old_range = f"{cache_entry_before.get('available_start')}~{cache_entry_before.get('available_end')}"
                new_range = f"{probed.get('available_start')}~{probed.get('available_end')}"
                sched_cache[cache_key] = probed
                cache_entry = probed
                # checked_at만 바뀐 재탐색까지 커밋하면 커밋이 과도하게 쌓이므로,
                # 파일은 항상 갱신하되(다음 TTL 기준점) 커밋은 실제 변경 시에만 한다.
                save_schedule_cache(sched_cache)
                if is_first_probe:
                    print(f"[{now_str}] — {name} 운영 기간 최초 확인: {new_range}", flush=True)
                elif changed:
                    prefix = "↻ 운영 기간 초기화 완료" if forced else "🔄 운영 기간 변경 감지"
                    print(f"[{now_str}] {prefix}: {name} {old_range} → {new_range}", flush=True)
                elif forced:
                    print(f"[{now_str}] ↻ {name} 운영 기간 초기화 완료: {new_range} (변경 없음)", flush=True)
                else:
                    print(f"[{now_str}] — {name} 운영 기간 재확인: {new_range} (변경 없음)", flush=True)

                # forced일 때 변경이 없어도 커밋해야 한다. 요청 처리 완료 판정이 원격
                # checked_at 기준이라, 안 올리면 요청이 계속 유효해 매 회차 재탐색이 반복된다.
                if is_first_probe or changed or forced:
                    commit_schedule_cache()

                if changed and not is_first_probe:
                    body = _describe_period_change(cache_entry_before, probed)
                    # 자동예약 날짜를 직접 지정해 둔 항목은 기간이 늘어나도 그 날짜만 시도한다.
                    # 늘어난 날짜를 놓치기 쉬운 지점이라 변경 내용에 같이 적어둔다.
                    _ab = _auto_book_cfg(item)
                    if _ab and _ab["dates"]:
                        body += "\n⚠️ 자동예약 날짜가 지정돼 있어 새로 늘어난 날짜는 대상이 아닙니다."
                    if PERIOD_CHANGE_NTFY and ntfy_topic:
                        send_ntfy(ntfy_topic, f"🔄 {name} 운영 기간 변경", body, url)
                    else:
                        # 알림은 끄고 로그에만 남긴다 (PERIOD_CHANGE_NTFY=1로 다시 켤 수 있다).
                        for line in body.splitlines():
                            print(f"[{now_str}]    {line}", flush=True)
            elif not is_first_probe:
                print(f"[{now_str}] [경고] {name} 운영 기간 재확인 실패 — 기존 캐시 유지", flush=True)

        avail_start = cache_entry.get("available_start")
        avail_end   = cache_entry.get("available_end")
        # 자동예약에서 날짜를 지정하지 않았을 때의 탐색 범위 (= 등록된 예약 기간)
        ab_period = booking_period(cache_entry)

        # 업체 설정 사전예약 제한 (RI02 = 일 단위, RI03 = 시간 단위 마감)
        ba_code  = cache_entry.get("booking_available_code", "RI01")
        ba_value = int(cache_entry.get("booking_available_value") or 0)
        # cutoff_date: 이 날짜 미만인 datekey는 예약 불가 (당일 포함)
        # cutoff_dt  : 이 시각 이전에 시작하는 회차는 예약 불가
        cutoff_date, cutoff_dt = booking_cutoffs(ba_code, ba_value, now_kst)

        item_id   = item.get("id", name)
        # 예약창 확인은 여기서 하지 않는다. 알릴 자리를 실제로 찾은 뒤에야
        # 게이트가 필요할 때 브라우저를 켠다 (UrlGate 참고).
        gate = UrlGate(item, item_id, url, name, alerted, ntfy_topic, now_str)
        vanished_dates: list[str] = []   # 이번 회차에 자리가 있다가 0이 된 날짜
        # 재고 변경 알림은 날짜별 판정이 다 끝난 뒤에 보낸다. 자리 알림이 나간
        # 날짜는 접어야 하는데, 그 여부는 아래 분기를 다 지나야 정해진다.
        pending_stock: list[tuple[str, dict]] = []
        slot_alerted: set = set()        # 이번 회차에 자리 알림이 나간 날짜
        stock_at_before = alerted.get(f"{item_id}{STOCK_AT_SUFFIX}")

        result = check_availability(parsed["biz_id"], parsed["item_id"], parsed["service_id"], target_dates_only)
        if result is None:
            print(f"[{now_str}] {name} — API 실패 (자리 미확인, 예약창 확인 생략)", flush=True)
            _note_url_skip("API 실패")
            continue

        days_map = {d["dateKey"]: d for d in result["days"]}
        window_open, window_reason = booking_window_status(item, result["sale_start_date"], result["sale_end_date"])
        weekdays = ["월", "화", "수", "목", "금", "토", "일"]

        if not target_dates_only:
            all_summary = result.get("_all_summary") or []
            discovered = [d["dateKey"] for d in all_summary if d.get("isSaleDay")]

            scan_start = now_kst.date()
            if avail_start and avail_start > scan_start.isoformat():
                scan_start = date.fromisoformat(avail_start)
            scan_end = date.fromisoformat(avail_end) if avail_end else scan_start + timedelta(days=30)

            if not discovered and cache_entry and not (avail_start or avail_end):
                # 월별 요약도 비고 운영 기간도 못 찾은 항목(2026-10-02 아이쁘: 10-01 종료 후).
                # 종전에는 회차마다 30일을 훑었지만 운영 기간 확인이 이미 같은 스캔을 하고
                # 아무것도 못 찾았다는 뜻이다. 회차에서는 건너뛰고, 날짜가 열리면
                # 운영 기간 재확인(NO_PERIOD_REPROBE_MIN마다)이 찾아 다음 회차부터 본다.
                # 운영 기간 확인 자체가 실패해 캐시가 비었으면(cache_entry 없음) 판단
                # 근거가 없으므로 종전처럼 훑는다.
                log_state(f"{item_id}:nosale",
                          f"— {name} 운영 기간 없음 (종료 또는 미오픈) — "
                          f"{NO_PERIOD_REPROBE_MIN}분마다 재확인", now_str=now_str)
                continue
            if not discovered:
                # 월별 요약은 비어도 운영 기간은 알면 그 기간만 훑는다 (딥티크 등).
                # 받은 슬롯은 아래 판정에 그대로 쓰므로 추가 비용이 없다.
                log_state(f"{item_id}:scan", f"— {name} 전체 날짜 스캔 중...", now_str=now_str)
                scan_keys = [(scan_start + timedelta(days=i)).isoformat()
                             for i in range((scan_end - scan_start).days + 1)]
                scanned = fetch_slots_many(parsed, scan_keys)
                discovered.extend(dk for dk in scan_keys
                                  if scanned[dk]["queried"] and scanned[dk].get("all_slots"))
                # 스캔에서 받은 결과를 아래 판정 루프가 그대로 쓴다 (같은 요청 두 번 X)
                _slot_cache.clear()
                _slot_cache.update({(parsed["item_id"], dk): scanned[dk] for dk in discovered})
            elif not avail_end:
                last_known = date.fromisoformat(max(discovered))
                ext_start = last_known + timedelta(days=1)
                if ext_start <= scan_end:
                    print(f"[{now_str}] — {name} API 윈도우 너머 스캔 중 ({ext_start}~{scan_end})...", flush=True)
                    ext_keys = [(ext_start + timedelta(days=i)).isoformat()
                                for i in range((scan_end - ext_start).days + 1)]
                    scanned = fetch_slots_many(parsed, ext_keys)
                    discovered.extend(dk for dk in ext_keys
                                      if scanned[dk]["queried"] and scanned[dk].get("all_slots"))

            if not discovered:
                log_state(f"{item_id}:nosale", f"— {name} 판매 중인 날짜 없음 (캐시 기간 내)", now_str=now_str)
                continue
            effective_dates = discovered
        else:
            effective_dates = target_dates_only

        # schedule_cache.json의 알려진 운영 기간 내로 탐색 범위 제한
        if avail_start or avail_end:
            trimmed = [
                d for d in effective_dates
                if (not avail_start or d >= avail_start) and (not avail_end or d <= avail_end)
            ]
            if len(trimmed) < len(effective_dates):
                log_state(f"{item_id}:trim",
                          f"— {name} 운영 기간({avail_start}~{avail_end}) 외 날짜 "
                          f"{len(effective_dates)-len(trimmed)}개 제외", now_str=now_str)
            effective_dates = trimmed

        if not target_dates_only:
            drop_stale_stock(alerted, item_id, name, effective_dates, today_str, now_str)

        # 아래 루프가 날짜마다 슬롯을 하나씩 부른다 → 미리 동시에 받아 둔다.
        # 루프가 건너뛸 날짜(지난 날짜, 오늘인데 감시 시간대가 이미 지남)는 뺀다.
        _now_hm = now_kst.strftime("%H:%M")
        need = [dk for dk in effective_dates
                if dk >= today_str and (parsed["item_id"], dk) not in _slot_cache
                and not (dk == today_str and target_time_map.get(dk) is not None
                         and _now_hm > target_time_map[dk][1])]
        if need:
            for dk, si in fetch_slots_many(parsed, need).items():
                _slot_cache[(parsed["item_id"], dk)] = si

        for datekey in effective_dates:
            dow       = weekdays[date.fromisoformat(datekey).weekday()]
            date_str  = f"{datekey[5:]}({dow})"
            alert_key = f"{item_id}:{datekey}"
            # 날짜 하나 = 상태 하나. 어느 분기로 가든 같은 key로 비교해야
            # 매진 ↔ 자리 있음 같은 분기 전환이 '변화'로 잡힌다.
            log_key   = f"log:{item_id}:{datekey}"
            time_range = target_time_map.get(datekey)

            if datekey < today_str:
                continue
            # 업체 사전예약 제한: cutoff_date 미만 날짜는 예약 불가 → 알림만 제외, 로그는 그대로 표시
            is_restricted = bool(cutoff_date and date.fromisoformat(datekey) < cutoff_date)
            if is_restricted:
                # 제한이 풀리는 날 처음 보는 자리처럼 알리도록 기록을 비운다.
                # :closed도 같이 비운다 — 안 그러면 제한이 풀린 뒤 '이미 알린 자리'로
                # 잡혀 알림이 나가지 않는다.
                forget_slots(alerted, alert_key)
            restriction_note = (f" — 사전예약 제한 ({ba_value}{restriction_unit(ba_code)} 전 마감)"
                                if is_restricted else "")
            if datekey == today_str and time_range is not None:
                _, t_to = time_range
                if now_kst.strftime("%H:%M") > t_to:
                    continue

            d = days_map.get(datekey)

            # 일별 요약에 이 날짜가 아예 없는 상품이 있다. 그대로 두면 슬롯이 멀쩡히
            # 남아 있어도 아래 매진 경로로 떨어져 "예약불가"로만 적힌다 → 시간대
            # 합계로 요약을 대신 만들어 준다 (synth_day_summary 참고). 여기서 받아 둔
            # 슬롯은 어느 경로로 가든 그대로 재사용해, 같은 요청이 두 번 나가지 않게 한다.
            day_slots = None
            if d is None:
                day_slots = get_slots(parsed, datekey)
                d = synth_day_summary(datekey, day_slots)

            # hasBookableSlots는 시간대 슬롯이 있는 상품 기준이라, 일 단위로만 재고를
            # 내려주는 상품에서는 판매 중인데도 false로 온다. 판매일이고 일별 재고가
            # 남아 있으면 슬롯을 한 번 더 확인한다 (실제 마감 여부는 알림 직전
            # 캘린더 API 교차 확인이 걸러 준다).
            if d is not None and (d["hasBookableSlots"] or day_has_stock(d)):
                slot_info = fetch_day_slots(parsed, datekey, d, day_slots)
                # 일 단위 상품은 고를 시간대가 없다 → 시간 범위 필터는 적용하지 않는다
                is_day_unit = bool(slot_info.get("day_unit"))

                if time_range is not None:
                    t_from, t_to = time_range
                    if slot_info["queried"] and not is_day_unit:
                        range_slots = [
                            s for s in slot_info.get("all_slots", [])
                            if t_from <= s["unitStartTime"][11:16] <= t_to
                        ]
                        slot_info = {
                            **slot_info,
                            "times": [t for t in slot_info["times"] if t_from <= t <= t_to],
                            "range_stock":   sum(s.get("unitStock",        0) for s in range_slots),
                            "range_booking": sum(s.get("unitBookingCount", 0) for s in range_slots),
                            "range_slots":   range_slots,
                        }
                time_hint = f" [{t_from}~{t_to}]" if (time_range is not None and not is_day_unit) else ""

                # 재고 변경 감지는 아래 분기(자리 있음 / 시간대 없음 / 예약 가능 자리
                # 없음)가 갈리기 전에 한 곳에서 한다. 어느 분기로 가든 같은 슬롯
                # 목록을 기준으로 비교해야 분기 전환이 가짜 변경으로 잡히지 않는다.
                if slot_info["queried"]:
                    # 시간 범위가 실제로 걸린 회차에만 range_slots가 있다 (일 단위
                    # 상품은 고를 시간대가 없어 범위를 적용하지 않는다) → 스냅샷에
                    # 같이 남기는 감시 범위도 그 기준에 맞춘다.
                    _sc = note_stock_change(
                        alerted, item_id, datekey, name, date_str, url,
                        slot_info.get("range_slots", slot_info.get("all_slots", [])),
                        now_str, datekey == today_str, notify=not is_restricted,
                        scope=watch_scope(time_range) if "range_slots" in slot_info else "")
                    for _p in _sc:
                        pending_stock.append((datekey, _p))

                # 볼 수 있는 시간대가 하나도 없는 날. 일별 재고가 남아 있어도 살 수 있는
                # 시간대가 없으면 자리가 아니다 (일별 재고에는 영업시간 밖 몫까지 들어 있다).
                if slot_info["queried"] and slot_info["total"] == 0:
                    if forget_slots(alerted, alert_key):
                        vanished_dates.append(datekey)
                    reason = "오늘 남은 시간대 없음 (모두 지남)" if datekey == today_str \
                        else "예약 가능한 시간대 없음"
                    log_state(log_key, f"⏭ {name} {date_str} {reason}", now_str=now_str)
                    continue

                if slot_info["queried"] and slot_info["total"] > 0 and not slot_info["times"]:
                    if forget_slots(alerted, alert_key):
                        vanished_dates.append(datekey)
                    ref_slots = slot_info.get("range_slots", slot_info.get("all_slots", []))
                    s_stock, s_booking = slot_totals(ref_slots)
                    d_stock   = slot_info.get("range_stock",   d["stock"])
                    d_booking = slot_info.get("range_booking", d["bookingCount"])
                    log_state(log_key,
                              f"❌ {name} {date_str}{time_hint} 예약 가능 자리 없음 "
                              f"(재고:{s_stock} / 예약:{s_booking})"
                              f"{daily_note((s_stock, s_booking), (d_stock, d_booking))}",
                              now_str=now_str)
                    continue

                # 재고 숫자는 판정에 쓴 슬롯 기준으로 낸다. 일별 요약은 갱신이 늦어
                # 자리가 이미 팔린 뒤에도 남은 것처럼 보인다 (daily_note 참고).
                d_stock   = slot_info.get("range_stock",   d["stock"])
                d_booking = slot_info.get("range_booking", d["bookingCount"])
                ref_slots = slot_info.get("range_slots", slot_info.get("all_slots", []))
                r_stock, r_booking = slot_totals(ref_slots) if ref_slots else (d_stock, d_booking)
                available = r_stock - r_booking

                per_slot = [
                    (s["unitStartTime"][11:16], s.get("unitStock", 0) - s.get("unitBookingCount", 0))
                    for s in ref_slots
                    if s.get("unitStock", 0) - s.get("unitBookingCount", 0) > 0
                ]
                # RI03(시간 단위 마감): 곧 시작하는 회차는 재고가 남아 있어도 예약이
                # 닫힌다. 예약 페이지는 그 회차의 버튼을 아예 그리지 않는다.
                per_slot, blocked_slots = split_by_cutoff(per_slot, datekey, cutoff_dt)
                # 하루 정원: 회차 정원과 별도로 하루 정원이 걸린 상품은 하루 잔여가 실제
                # 자리 수의 상한이다 (스포티파이: 회차 280/40·280/26인데 하루 560/559 —
                # 실제로 잡을 수 있는 건 1자리). 회차 숫자 그대로 "241·255자리"라고
                # 알리면 이미 거의 찬 날을 자리 많은 날로 읽게 된다 (2026-10-15 14:10).
                # 일 단위 상품의 [종일] 슬롯은 원래 하루 숫자라 그대로 둔다.
                if (d is not None and not d.get("_synthetic") and not is_day_unit
                        and (d.get("stock") or 0) > 0):
                    day_left = (d.get("stock") or 0) - (d.get("bookingCount") or 0)
                    if day_left < sum(c for _, c in per_slot):
                        per_slot = [(t, min(c, day_left)) for t, c in per_slot if day_left > 0]
                # 자리 수는 알릴 수 있는 회차 기준으로 다시 센다. 재고/예약 총합은
                # 마감된 회차까지 포함한 원본 그대로 두어 로그에서 대조가 되게 한다.
                available = sum(c for _, c in per_slot)
                blocked_note = (f" · 마감 제외 "
                                + " ".join(f"{t}({c})" for t, c in blocked_slots)
                                + f" ({ba_value}{restriction_unit(ba_code)} 전 마감)"
                                if blocked_slots else "")
                stock_info = (f"재고:{r_stock} / 예약:{r_booking}"
                              + daily_note((r_stock, r_booking), (d_stock, d_booking)))

                # 남은 회차가 전부 마감에 걸렸다 = 지금 잡을 수 있는 자리가 없다.
                # 알림 기록도 비워, 나중에 다시 잡을 수 있게 되면 처음 보는 자리처럼 알린다.
                if not per_slot:
                    if forget_slots(alerted, alert_key):
                        vanished_dates.append(datekey)
                    log_state(log_key,
                              f"⏳ {name} {date_str}{time_hint} 예약 마감 시간 지남 "
                              f"({stock_info}){blocked_note}", now_str=now_str)
                    continue

                if gate.closed:
                    closed_alert_key = f"{alert_key}:closed"
                    prev_slots = alerted.get(closed_alert_key)
                    log_parts, increased = _format_slot_parts(per_slot, prev_slots)

                    log_state(log_key,
                              f"🔒 {name} {date_str}{time_hint} {', '.join(log_parts)} "
                              f"({stock_info}){blocked_note} - 예약창 닫힘"
                              f"{' (예매 기한 종료)' if gate.ended else ''}{restriction_note}",
                              now_str=now_str)

                    cal_ok = True
                    if not is_restricted and available > 0 and (prev_slots is None or increased):
                        cal_ok = fetch_calendar_day_status(parsed["service_id"], parsed["biz_id"], datekey)
                        _log_alert_diagnostics(name, date_str, d, slot_info, ref_slots,
                                               cal_ok, ba_code, ba_value, "닫힘")
                        if cal_ok is False:
                            print(f"  [교차확인] 캘린더 API 기준 {date_str} 마감 — 알림 생략 (재고 정보 지연 의심)", flush=True)
                        else:
                            why = "예매 기한 종료" if gate.ended else "예약창 닫힘"
                            if increased:
                                title = f"🔒 {name} 자리 추가됨 ({why})"
                            else:
                                title = f"🔒 {name} 자리 있음 ({why})"
                            body = f"{date_str}{time_hint} " + " ".join(f"{t}({c})" for t, c in per_slot)
                            slot_alerted.add(datekey)
                            record_history("alert", item_id, name, date=datekey,
                                           level="closed", title=title, slots=dict(per_slot))
                            if ntfy_topic:
                                send_ntfy(ntfy_topic, title, body, url)
                    # 알림을 보냈든 안 보냈든 이번 회차의 자리 구성을 그대로 기록한다
                    # (🎉 분기와 같은 규칙). 종전에는 알림이 나갈 때만 갱신해서, 자리가
                    # 줄어든 뒤에도 기록은 옛 구성으로 남았다. 그 상태에서 같은 시간대에
                    # 자리가 다시 나면 c - prev.get(t)가 0이라 '증가'로 안 잡혀 알림이
                    # 영영 나가지 않았다 (2026-09-08 하겐다즈 09-08: 15:00·17:00이
                    # 사라진 뒤에도 기록에는 세 자리가 그대로 남아 있었다).
                    if is_restricted:
                        alerted.pop(closed_alert_key, None)
                    elif cal_ok is not False:
                        if per_slot:
                            alerted[closed_alert_key] = dict(per_slot)
                        else:
                            alerted.pop(closed_alert_key, None)
                elif window_open:
                    prev_slots = alerted.get(alert_key)
                    log_parts, increased = _format_slot_parts(per_slot, prev_slots)

                    log_state(log_key,
                              f"🎉 {name} {date_str}{time_hint} {', '.join(log_parts)} "
                              f"({stock_info}){blocked_note}{restriction_note}", now_str=now_str)

                    if not is_restricted:
                        cal_ok = True
                        if prev_slots is None or increased:
                            # 예약창이 방금 닫힘→열림으로 바뀐 회차도 그대로 알린다.
                            # 예전에는 이 회차의 알림을 "다음 주기에 재확인"한다며
                            # 건너뛰었는데, 아래에서 alerted[alert_key]가 채워지는 바람에
                            # 다음 주기에는 prev_slots가 있어 알림 조건이 아예 성립하지
                            # 않았다 — 한 회차 지연이 아니라 그 자리에 대한 영구 생략이었다.
                            # 전환 직후 재고가 흔들리는 건 아래 캘린더 교차확인이 거른다.
                            cal_ok = fetch_calendar_day_status(parsed["service_id"], parsed["biz_id"], datekey)
                            _log_alert_diagnostics(name, date_str, d, slot_info, ref_slots,
                                                   cal_ok, ba_code, ba_value, "오픈")
                            if cal_ok is False:
                                print(f"  [교차확인] 캘린더 API 기준 {date_str} 마감 — 알림·자동예약 생략 "
                                      f"(재고 정보 지연 의심)", flush=True)
                            else:
                                if prev_slots is None:
                                    title = f"🎉 {name} 예약 가능!"
                                else:
                                    inc_str = ", ".join(f"{t}(+{d})" for t, d in increased)
                                    title = f"🎉 {name} 자리 추가됨 - {inc_str}"
                                body = f"{date_str}{time_hint} " + " ".join(f"{t}({c})" for t, c in per_slot)
                                slot_alerted.add(datekey)
                                record_history("alert", item_id, name, date=datekey,
                                               level="open", title=title, slots=dict(per_slot))
                                if ntfy_topic:
                                    send_ntfy(ntfy_topic, title, body, url)
                        if cal_ok is not False:
                            alerted[alert_key] = dict(per_slot)
                            maybe_auto_book(item, item_id, url, datekey, per_slot,
                                            base_ntfy_topic, alerted, ab_period, gate)
                else:
                    alerted.pop(alert_key, None)
                    pre_key = f"{alert_key}:pre"
                    log_parts, _ = _format_slot_parts(per_slot, None)
                    log_state(log_key,
                              f"⏳ {name} {date_str}{time_hint} {', '.join(log_parts)} "
                              f"({stock_info}) · {window_reason}{restriction_note}", now_str=now_str)
                    if not is_restricted and pre_key not in alerted:
                        if item.get("booking_open_datetime"):
                            open_dt = _parse_dt(item["booking_open_datetime"])
                            open_str = open_dt.strftime("%m/%d %H:%M") if open_dt else "?"
                            title = f"⏳ {name} 자리있음 ({open_str} 오픈)"
                            body = f"{date_str}{time_hint} " + " ".join(f"{t}({c})" for t, c in per_slot)
                        else:
                            open_dt = _parse_dt(result.get("sale_start_date"))
                            title = f"⏳ {name} 자리 있음 ({_open_time_label(open_dt)})"
                            body = f"{date_str}{time_hint} " + " ".join(f"{t}({c})" for t, c in per_slot) + f"\n{window_reason}"
                        slot_alerted.add(datekey)
                        record_history("alert", item_id, name, date=datekey,
                                       level="pre", title=title, slots=dict(per_slot),
                                       reason=window_reason)
                        if ntfy_topic:
                            send_ntfy(ntfy_topic, title, body, url)
                        alerted[pre_key] = 1

            else:
                if forget_slots(alerted, alert_key):
                    vanished_dates.append(datekey)

                slot_info = day_slots if day_slots is not None else get_slots(parsed, datekey)
                all_slots = slot_info.get("all_slots", [])
                if time_range is not None:
                    _t_from, _t_to = time_range
                    range_slots = [s for s in all_slots
                                   if _t_from <= s["unitStartTime"][11:16] <= _t_to]
                else:
                    range_slots = all_slots

                # 일 단위 상품은 자리가 남아 있는 동안 위쪽 분기에서 fetch_day_slots가
                # 만든 [종일] 슬롯으로 잡힌다. 매진돼 이 분기로 넘어올 때 스냅샷 기준이
                # 슬롯→없음으로 바뀌면 매진이 "재고 회수"로 잘못 읽히므로, 여기서도
                # 같은 모양으로 맞춰 준다.
                track_slots = range_slots
                if (not all_slots and d is not None and time_range is None
                        and slot_info.get("api_slot_count") == 0):
                    track_slots = [{
                        "unitStartTime": f"{datekey} {DAY_UNIT_TIME}",
                        "unitStock": d.get("stock") or 0,
                        "unitBookingCount": d.get("bookingCount") or 0,
                    }]
                # 시간대가 있던 상품에서 hourlySchedule이 한 회차 빈 목록을 주는 경우가 있다
                # (2026-10-16 스포티파이: 03:39에 회차가 통째로 빠졌다가 06:34에 같은 숫자로
                # 돌아왔다). 그 회차를 [종일] 하루 숫자로 바꿔 끼우면 "잔여 1542→0",
                # "잔여 0→1542"가 재고 변동 알림으로 나가 매진인 날에 자리가 생긴 것처럼
                # 보인다. 직전 스냅샷에 시간대가 있었으면 이번 회차는 비교를 건너뛴다.
                prev_snap = alerted.get(f"{item_id}:{datekey}{STOCK_KEY_SUFFIX}")
                hourly_dropped = (track_slots is not range_slots and isinstance(prev_snap, dict)
                                  and any(t != DAY_UNIT_TIME for t in prev_snap))
                if slot_info["queried"] and not hourly_dropped:
                    _sc = note_stock_change(
                        alerted, item_id, datekey, name, date_str, url,
                        track_slots, now_str, datekey == today_str,
                        notify=not is_restricted, scope=watch_scope(time_range))
                    for _p in _sc:
                        pending_stock.append((datekey, _p))

                if datekey == today_str and slot_info["queried"] and not all_slots:
                    continue

                def _sold_out_label(r_stock: int, r_booking: int) -> str:
                    # 하루 정원이 찬 날 (스포티파이: 회차 280/27이 남아 보여도 하루 560/560).
                    # 회차 합계를 적으면 자리가 많은 것처럼 읽히므로 하루 숫자를 적는다.
                    if (d is not None and d.get("isSaleDay")
                            and 0 < (d.get("stock") or 0) <= (d.get("bookingCount") or 0)):
                        return f"매진 — 하루 정원 마감 (재고:{d['stock']} / 예약:{d['bookingCount']})"
                    if r_stock > r_booking:
                        # 재고가 남았는데 여기까지 왔다 = 판매일이 아니거나 일별 요약이 없는 날
                        if d is not None and not d.get("isSaleDay"):
                            return f"판매일 아님 (재고:{r_stock} / 예약:{r_booking})"
                        return f"예약불가 (재고:{r_stock} / 예약:{r_booking})"
                    return f"매진 (재고:{r_stock} / 예약:{r_booking})"

                if time_range is not None:
                    t_from, t_to = time_range
                    time_hint = f" [{t_from}~{t_to}]"
                    if range_slots:
                        r_stock   = sum(s.get("unitStock",        0) for s in range_slots)
                        r_booking = sum(s.get("unitBookingCount", 0) for s in range_slots)
                    elif slot_info["queried"]:
                        r_stock = r_booking = 0
                    elif d is not None:
                        r_stock, r_booking = d["stock"], d["bookingCount"]
                    else:
                        r_stock = r_booking = None
                else:
                    time_hint = ""
                    if all_slots:
                        r_stock   = sum(s.get("unitStock",        0) for s in all_slots)
                        r_booking = sum(s.get("unitBookingCount", 0) for s in all_slots)
                    elif d is not None:
                        r_stock, r_booking = d["stock"], d["bookingCount"]
                    else:
                        r_stock = r_booking = None

                if r_stock is None:
                    log_state(log_key, f"❌ {name} {date_str}{time_hint} 매진 (재고 정보 없음)", now_str=now_str)
                    if has_target_dates:
                        _pruned_dates.append((item_id, datekey))
                    continue

                log_state(log_key,
                          f"❌ {name} {date_str}{time_hint} {_sold_out_label(r_stock, r_booking)}",
                          now_str=now_str)
                if has_target_dates and r_stock == 0:
                    _pruned_dates.append((item_id, datekey))

        # 자리 알림이 나가지 않은 날짜만 📊로 알린다. 자리 알림은 "지금 잡을 수 있다"를
        # 알리고 📊는 "숫자가 이렇게 움직였다"를 알리는데, 같은 사건에 둘 다 울리면
        # 정작 급한 쪽이 묻힌다. 접힌 회차도 로그의 📊 줄은 위에서 이미 남았다.
        for _dk, _payload in pending_stock:
            if _dk not in slot_alerted:
                send_stock_change(ntfy_topic, _payload)

        # 자리가 사라진 회차에도 예약창은 한 번 본다. 자리가 없어졌다는 건 방금 누군가
        # 예약했다는 뜻이고, 매진 상태에서 그런 일이 일어나는 계기는 대개 예약창이 막
        # 열린 것이다. 종전에는 이 회차부터 확인을 끊어서, 열림 전환을 다음 자리가 날
        # 때까지 몰랐다 (UrlGate.probe 참고).
        if vanished_dates and not gate.consulted:
            log_state(f"{item_id}:vanish",
                      f"  [예약창] {name} — 자리 소멸({', '.join(vanished_dates)}), 예약창 확인",
                      sig=f"vanish:{','.join(vanished_dates)}", stamp=False)
            gate.probe(note="방금 자리 없어짐")

        # 자동예약 날짜 미지정 항목은 등록된 예약 기간 전체가 대상이다.
        # 감시 날짜를 좁게 잡아 위 루프가 그 날짜만 돌았다면, 기간 안의 나머지 날짜를 여기서 마저 본다.
        if not gate.known_closed and window_open:
            sweep_auto_book_period(item, item_id, url, parsed, result.get("_all_summary") or [],
                                   ab_period, set(effective_dates), cutoff_date, base_ntfy_topic,
                                   alerted, gate, cutoff_dt)

        # 여기까지 왔는데 게이트를 한 번도 안 건드렸다 = 알릴 자리가 없어서
        # 예약창을 볼 이유가 없었다는 뜻. 이 회차의 절감이 어디서 났는지 남긴다.
        if not gate.consulted:
            _note_url_skip("자리 없음")
            log_state(f"{item_id}:status", f"⏸ {name} — 자리 없음, 예약창 확인 생략",
                      sig="확인생략", now_str=now_str)

        # 알림은 바로 나가는데 재고 페이지는 회차 끝 커밋을 기다렸다 (2026-12-15 듀오마트:
        # 17:46:24 알림 → 17:47:12 커밋). 새로 등록한 항목의 첫 재고는 나머지 항목을 기다리지
        # 않고 올린다. 이미 있던 항목의 변동(취소표·재고 추가 포함)은 회차 끝 커밋에
        # 맡긴다 — 푸시마다 2~3초씩 감시가 멈춘다. 자동예약 디스패치보다는 뒤에 둔다.
        if (publish is not None and stock_at_before is None
                and f"{item_id}{STOCK_AT_SUFFIX}" in alerted):
            publish()

    if limit_skipped:
        print(f"[{now_str}] ⏭ 네이버 속도 제한 — 이번 회차 나머지 {len(limit_skipped)}개 건너뜀 "
              f"({', '.join(limit_skipped)})", flush=True)

    if _pruned_dates:
        prune_dead_dates(_pruned_dates)

    log_url_check_summary()
    log_round_summary()


def prune_dead_dates(pruned: list) -> None:
    """재고가 0이거나 재고 정보가 없는 날짜를 monitors.json의 target_dates에서 제거.
    매진(재고>0, 예약마감)은 취소표 발생 가능성이 있어 계속 추적 대상으로 남겨야 하므로 건드리지 않는다."""
    try:
        cfg = json.loads(MONITORS_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[경고] monitors.json 읽기 실패, 날짜 정리 건너뜀: {exc}", flush=True)
        return

    dead_by_item: dict[str, set] = {}
    for item_id, datekey in pruned:
        dead_by_item.setdefault(item_id, set()).add(datekey)

    changed = False
    removed_log = []
    for m in cfg.get("monitors", []):
        item_id = m.get("id", m.get("name", ""))
        dead = dead_by_item.get(item_id)
        if not dead:
            continue
        kept = [d for d in m.get("target_dates", []) if d.strip().split(" ", 1)[0] not in dead]
        if len(kept) != len(m.get("target_dates", [])):
            removed = [d for d in m.get("target_dates", []) if d not in kept]
            removed_log.append(f"{m.get('name', item_id)}: {', '.join(removed)}")
            m["target_dates"] = kept
            changed = True

    if not changed:
        return

    try:
        MONITORS_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
    except Exception as exc:
        print(f"[경고] monitors.json 쓰기 실패, 날짜 정리 건너뜀: {exc}", flush=True)
        return

    print(f"  → 재고 없는 날짜 정리: {'; '.join(removed_log)}", flush=True)
    # 손으로 git을 부르던 자리였다. --autostash가 없어서, 같은 회차에 다른 데이터
    # 파일(booking_alerted.json 등)이 이미 수정돼 있으면 rebase가 "You have unstaged
    # changes"로 거부했다 (2026-09-11 16:43). 커밋은 로컬에 남고 푸시는 안 된 채
    # 경고만 찍혔는데, 뒤이은 알림 상태 푸시가 그 커밋까지 얹어 가면서 겨우 살아났다 —
    # 회차가 그 전에 끝났으면 컨테이너와 함께 사라졌을 것이다. commit_files는
    # --autostash와 푸시 경합 재시도를 이미 갖췄으므로 그쪽으로 보낸다.
    commit_files(["monitors.json"], "chore: 재고 없는 추적 날짜 정리", "monitors.json")


def ended_period(item: dict, cache: dict, today_str: str) -> str | None:
    """기간이 지난 팝업이면 그 종료일, 아니면(또는 확실하지 않으면) None.

    마지막으로 확인된 종료일이 지났고, 그 뒤에 성공한 재조회에서도 예약 날짜가 하나도
    없을 때만 끝난 것으로 본다. 조회가 실패하면 캐시가 그대로라 끝난 것으로 치지 않는다.
    앞으로의 감시 날짜나 자동예약이 걸려 있으면 사용자가 기다리는 중이므로 남긴다.
    """
    parsed = parse_naver_url(item.get("url", ""))
    if not parsed:
        return None
    entry = cache.get(f"{parsed['service_id']}_{parsed['biz_id']}_{parsed['item_id']}") or {}
    last_end = _date_only(entry.get("last_end"))
    if entry.get("available_end") or not last_end or last_end >= today_str:
        return None
    if (_date_only(entry.get("checked_at")) or "") <= last_end:
        return None
    ab = _auto_book_cfg(item) or {}
    waiting = [*item.get("target_dates", []), *ab.get("dates", []), ab.get("start_at") or ""]
    if any(str(d).strip()[:10] >= today_str for d in waiting):
        return None
    return last_end


def delete_ended_monitors(monitors: list) -> list:
    """기간이 지난 팝업을 monitors.json에서 지우고, 남은 항목 목록을 돌려준다.

    웹앱도 같은 파일을 수시로 저장하므로 로컬 파일을 고쳐 푸시하지 않고, 웹앱처럼
    contents API로 최신본을 읽어 sha와 함께 쓴다. 그 사이 누가 저장했으면 GitHub이
    거절하고(409), 다음 회차에 다시 시도한다 — 남의 변경을 덮어쓰지 않는다.
    """
    today_str = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
    cache = load_schedule_cache()
    if not any(ended_period(m, cache, today_str) for m in monitors):
        return monitors
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if not token:
        return monitors     # 로컬 실행: 저장소를 건드리지 않는다
    repo = os.environ.get("GITHUB_REPOSITORY", "DuckOnDesk/naver-booking-monitor")
    api = f"https://api.github.com/repos/{repo}/contents/monitors.json"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    try:
        resp = requests.get(f"{api}?ref=main", timeout=10, headers=headers)
        resp.raise_for_status()
        cur = resp.json()
        cfg = json.loads(base64.b64decode(cur["content"]).decode("utf-8"))
        # 방금 사용자가 고쳤을 수 있으니 최신본으로 다시 판정한다
        ended = [(m, end) for m in cfg["monitors"] if (end := ended_period(m, cache, today_str))]
        if ended:
            gone = [m for m, _ in ended]
            cfg["monitors"] = [m for m in cfg["monitors"] if m not in gone]
            label = ", ".join(f"{m.get('name', '?')} (~{end})" for m, end in ended)
            content = json.dumps(cfg, ensure_ascii=False, indent=2)
            requests.put(api, timeout=10, headers=headers, json={
                "message": f"기간 종료 자동 삭제: {label}",
                "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
                "sha": cur["sha"], "branch": "main",
            }).raise_for_status()
            print(f"🗑 기간이 지난 팝업 자동 삭제: {label}", flush=True)
        return [m for m in monitors if not ended_period(m, cache, today_str)
                or any(m.get("id") == k.get("id") for k in cfg["monitors"])]
    except Exception as exc:
        print(f"[경고] 기간 지난 팝업 자동 삭제 실패 (다음 회차에 재시도): {_exc_label(exc)}", flush=True)
        return monitors


def print_startup_info(active: list) -> None:
    """시작 시 각 모니터 항목의 예약 오픈 시각을 조회해 출력."""
    print("=== 예약 오픈 정보 조회 중... ===", flush=True)
    for m in active:
        name = m.get("name", "?")
        url  = m.get("url", "")
        if m.get("type") == "kakao":
            ticket_id = parse_kakao_url(url)
            print(f"  • {name} | 카카오 예약 (ticketId={ticket_id})", flush=True)
            continue
        parsed = parse_naver_url(url)
        if not parsed:
            print(f"  • {name}: URL 파싱 실패", flush=True)
            continue

        final_url = _playwright_final_url(url)
        print(f"    [진단] URL 최종 도착지: {final_url[:120]}", flush=True)
        if "/error/" in final_url:
            print(f"  • {name} | 예약창: 닫힘 🔒 (에러 페이지로 리다이렉트)", flush=True)
            continue

        raw = m.get("target_dates", [])
        dates_only = [e.split(" ")[0] for e in raw]
        result = check_availability(parsed["biz_id"], parsed["item_id"], parsed["service_id"], dates_only)
        dates_label = ", ".join(raw) or "전체"

        if result is None:
            print(f"  • {name} [{dates_label}] | 예약창: 조회 실패", flush=True)
            continue

        is_open, _ = booking_window_status(m, result["sale_start_date"], result["sale_end_date"])
        open_src = m.get("booking_open_datetime") or result.get("sale_start_date")
        dt = _parse_dt(open_src)
        all_summary = result.get("_all_summary") or []

        print(f"    [진단] saleStartDate={result['sale_start_date']} / saleEndDate={result['sale_end_date']}", flush=True)

        if not is_open and dt:
            status = f"오픈 예정 → {dt.strftime('%Y/%m/%d %H:%M')} ⏳"
        elif not is_open:
            status = "오픈 시각 정보 없음 (monitors.json에 booking_open_datetime 설정 가능)"
        elif not all_summary:
            status = "오픈됨 ✅ (월별 스케줄 없음 — 날짜별 개별 조회로 모니터링)"
        else:
            status = "오픈됨 ✅"

        if dates_only:
            range_label = f"{dates_only[0]}~{dates_only[-1]} ({len(dates_only)}일)" if len(dates_only) > 3 else ", ".join(dates_only)
        else:
            range_label = "전체"
        print(f"  • {name} [{range_label}] | 예약창: {status}", flush=True)


def _merge_hour_range(cur: tuple[str, str] | None, slots: list) -> tuple[str, str] | None:
    """슬롯 목록에서 운영 시간(첫 회차~마지막 회차)을 뽑아 지금까지의 범위와 합친다.

    날짜마다 운영 시간이 다른 팝업(평일 단축 운영 등)이 있으므로 합집합으로 넓힌다 —
    좁게 잡으면 웹앱의 시간 선택에서 실제로 있는 회차를 못 고른다. 시간대 없는
    일 단위 상품은 슬롯에 시각이 없어 None으로 남는다 (웹앱이 종전 목록을 쓴다).
    """
    times = sorted((s.get("unitStartTime") or "")[11:16] for s in slots or []
                   if (s.get("unitStartTime") or "")[11:16])
    if not times:
        return cur
    if cur is None:
        return times[0], times[-1]
    return min(cur[0], times[0]), max(cur[1], times[-1])


# 운영 기간 재확인(TTL 만료분)은 자리 확인 회차를 붙잡지 않도록 백그라운드에서 돈다.
# 30일 스캔·예약 제한 조회가 겹치면 한 건에 30~40초라, 매시간 그 회차가 100초를
# 넘겼다 (2026-10-02 로그). 결과 반영(캐시 저장·커밋·알림)은 메인 스레드가 다음
# 회차에 그 항목 차례에서 한다. 처음 보는 항목과 웹앱의 "운영 기간 초기화" 요청은
# 결과가 바로 필요하므로 종전처럼 그 자리에서 기다린다.
_probe_pool: ThreadPoolExecutor | None = None
_probe_futures: dict[str, Future] = {}      # cache_key → 진행 중인 재확인


def submit_reprobe(cache_key: str, parsed: dict) -> bool:
    """백그라운드 재확인을 건다. 이미 진행 중이면 False."""
    global _probe_pool
    if cache_key in _probe_futures:
        return False
    if _probe_pool is None:
        _probe_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="reprobe")
    _probe_futures[cache_key] = _probe_pool.submit(probe_schedule_period, parsed)
    return True


def take_reprobe(cache_key: str) -> tuple[bool, dict | None]:
    """끝난 재확인 결과를 꺼낸다. (끝났는지, 결과)."""
    fut = _probe_futures.get(cache_key)
    if fut is None or not fut.done():
        return False, None
    del _probe_futures[cache_key]
    try:
        return True, fut.result()
    except Exception as exc:
        print(f"  [경고] 운영 기간 재확인 예외: {_exc_label(exc)}", flush=True)
        return True, None


def probe_schedule_period(parsed: dict) -> dict | None:
    """단일 팝업(URL 파싱 결과)의 실제 판매기간/예약 가능 기간을 조회해 캐시 항목으로 반환.
    조회에 실패하면 None을 반환한다."""
    now_kst = datetime.now(timezone(timedelta(hours=9))).isoformat()
    result = check_availability(parsed["biz_id"], parsed["item_id"], parsed["service_id"], [])
    if result is None:
        return None
    all_summary = result.get("_all_summary") or []
    discovered = sorted(d["dateKey"] for d in all_summary if d.get("isSaleDay"))
    hours: tuple[str, str] | None = None   # 운영 시간 (웹앱 시간 선택 범위)

    scan_end_cache = datetime.now(timezone(timedelta(hours=9))).date() + timedelta(days=30)
    if not discovered:
        # 월별 스케줄 API가 비어있는 경우 (예: 일부 팝업) — 날짜별 개별 조회로 운영 기간 추정
        scan_start = datetime.now(timezone(timedelta(hours=9))).date()
        scan_keys = [(scan_start + timedelta(days=i)).isoformat() for i in range(30)]
        for dk, si in fetch_slots_many(parsed, scan_keys).items():
            if si["queried"] and si.get("all_slots"):
                discovered.append(dk)
                hours = _merge_hour_range(hours, si["all_slots"])
        discovered.sort()
    else:
        # API 슬라이딩 윈도우 너머 날짜 추가 스캔
        last_known = date.fromisoformat(max(discovered))
        ext_start = last_known + timedelta(days=1)
        ext_keys = [(ext_start + timedelta(days=i)).isoformat()
                    for i in range((scan_end_cache - ext_start).days + 1)]
        for dk, si in fetch_slots_many(parsed, ext_keys).items():
            if si["queried"] and si.get("all_slots"):
                discovered.append(dk)
                hours = _merge_hour_range(hours, si["all_slots"])
        discovered.sort()

    # 위 스캔이 한 번도 슬롯을 못 본 경우(월별 API만으로 기간이 잡힌 흔한 경우)에만
    # 한 번 더 조회한다. 오늘은 지난 회차가 빠져 나와 운영 시작 시각이 늦게 잡히므로
    # 내일 이후 날짜를 고른다.
    if hours is None and discovered:
        today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
        probe_day = next((d for d in discovered if d > today), discovered[-1])
        si = fetch_slots(parsed["biz_id"], parsed["item_id"], parsed["service_id"], probe_day)
        if si["queried"]:
            hours = _merge_hour_range(hours, si.get("all_slots"))

    restriction = fetch_item_restrictions(parsed["biz_id"])
    code = restriction.get("booking_available_code")
    if code and code != "RI01":
        print(f"  [예약 제한] {code} / {restriction['booking_available_value']}"
              f"{restriction_unit(code)} 전 마감", flush=True)
    elif not restriction:
        print("  [예약 제한] 조회 실패 — 직전 값을 유지한다 (제한 없음으로 보지 않는다)",
              flush=True)

    return {
        "sale_start_date": result.get("sale_start_date"),
        "sale_end_date": result.get("sale_end_date"),
        "available_start": discovered[0] if discovered else None,
        "available_end": discovered[-1] if discovered else None,
        # 웹앱이 감시 시간 선택 목록을 이 범위로 좁힌다. 못 잡으면 None (종전 목록).
        "hour_from": hours[0] if hours else None,
        "hour_to":   hours[1] if hours else None,
        "checked_at": now_kst,
        "booking_available_code":  restriction.get("booking_available_code", "RI01"),
        "booking_available_value": restriction.get("booking_available_value", 0),
        # 위 두 값이 실제 조회 결과인지, 실패해서 채운 기본값인지 구분한다.
        # _merge_restriction이 이 플래그를 보고 직전 값을 살릴지 정한다.
        "restriction_ok": bool(restriction),
        # 계정당 예약 가능 인원 (0 = 제한 없음, None = 조회 실패). 웹앱 자동예약 폼이 띄운다.
        "max_person_booking_count": fetch_max_person_count(parsed["biz_id"], parsed["item_id"]),
    }


def build_schedule_cache(monitors: list) -> dict:
    """각 모니터(URL)별 팝업의 실제 판매기간/예약 가능 기간을 조회해 캐시 데이터로 정리.
    웹앱이 raw.githubusercontent.com에서 이 파일을 읽어 등록 폼/목록에 활용한다.

    TTL(SCHEDULE_CACHE_TTL_MIN) 안에 조회된 항목은 다시 조회하지 않는다. 이 함수는
    job이 시작할 때 첫 회차보다 먼저 도는데, 항목마다 12~15초가 걸려 8개면 그것만
    90초가 넘는다. 그동안은 감시가 한 번도 돌지 않는다 — 2026-08-17 QWER은 런이
    교체되는 3분 20초 사이에 예약창이 열렸다 자리가 다 나가 통째로 놓쳤고, 그중
    94초가 25분 전에 조회해 둔 항목을 다시 보느라 쓴 시간이었다.
    """
    try:
        old = json.loads(SCHEDULE_CACHE_FILE.read_text(encoding="utf-8")) \
            if SCHEDULE_CACHE_FILE.exists() else {}
    except Exception as exc:
        print(f"[경고] schedule_cache.json 읽기 실패, 전부 다시 조회: {exc}", flush=True)
        old = {}

    now_kst = datetime.now(timezone(timedelta(hours=9)))
    cache: dict = {}
    reused = 0
    for m in monitors:
        parsed = parse_naver_url(m.get("url", ""))
        if not parsed:
            continue
        key = f"{parsed['service_id']}_{parsed['biz_id']}_{parsed['item_id']}"
        if key in cache:
            continue
        prev = old.get(key)
        if prev and not _cache_entry_stale(prev, now_kst):
            cache[key] = prev
            reused += 1
            continue
        probed = probe_schedule_period(parsed)
        if probed is None:
            # 조회 실패로 항목을 잃으면 루프가 캐시 없음으로 보고 곧바로 다시 조회한다.
            # 예전 값이 있으면 그대로 들고 간다 (TTL이 지났으니 루프가 알아서 갱신).
            if prev:
                cache[key] = prev
            continue
        # 루프의 재탐색과 같은 규칙으로 병합한다. 그냥 덮어쓰면 예약 제한 조회가 실패한
        # 결과(RI01/0)가 직전 값을 지운다 — 2026-10-02 리베르: 런 시작 때마다 RI03/1이
        # RI01로 떨어져, 1시간 전 마감이라 못 잡는 14:00 회차에 🎉가 계속 나갔다.
        cache[key] = _merge_probed_period(prev, probed) if prev else probed
    if reused:
        print(f"  → 운영 기간 캐시 재사용 {reused}건 "
              f"(TTL {SCHEDULE_CACHE_TTL_MIN}분 이내, 재조회 생략)", flush=True)
    return cache


# ── 이력 기록 ────────────────────────────────────────────────────────
# Actions 로그는 90일이면 사라지고, 자리 확인 로그와 기록용 로그가 한 줄기로 섞여
# 있어 "언제 자리가 생기고 없어졌나"를 나중에 되짚기가 어렵다. 알림(ntfy)도 오래
# 남지 않는다. 그래서 같은 사건을 기계가 읽을 수 있는 형태로 따로 쌓아 둔다 —
# stock.html이 이 파일을 읽어 현황/이력 페이지를 그린다.
#
# 커밋은 늘지 않는다. booking_alerted.json이 이미 변화가 있는 회차마다 커밋되므로
# 같은 커밋에 얹는다 (commit_alerted).
HISTORY_DIR = Path(__file__).parent / "history"

# 몇 달치를 남길지. 0이면 지우지 않는다 (저장소가 계속 커지므로 권하지 않는다).
HISTORY_KEEP_MONTHS = _env_num("HISTORY_KEEP_MONTHS", 3)

_history_buf: list[tuple[str, str]] = []   # (YYYY-MM, JSON 한 줄)


def record_history(kind: str, item_id: str, name: str, **fields) -> None:
    """이력 한 줄을 버퍼에 쌓는다. 파일로 내리는 건 회차 끝의 flush_history.

    회차 도중에 파일을 열고 닫지 않는다 — 자리 확인이 급한 구간에서 디스크를
    건드려 봐야 얻을 게 없고, 커밋도 어차피 회차 끝에 한 번이다.
    """
    now = datetime.now(timezone(timedelta(hours=9)))
    try:
        rec = {"ts": now.isoformat(timespec="seconds"), "kind": kind,
               "item": item_id, "name": name, **fields}
        _history_buf.append((now.strftime("%Y-%m"), json.dumps(rec, ensure_ascii=False)))
    except Exception as exc:
        # 이력은 참고용이다. 여기서 예외를 올려 감시를 멈추게 하지 않는다.
        print(f"[경고] 이력 기록 실패 ({kind}/{name}): {exc}", flush=True)


def flush_history() -> list[str]:
    """쌓인 이력을 history/YYYY-MM.jsonl에 덧붙이고, 건드린 파일 경로를 돌려준다."""
    if not _history_buf:
        return []
    by_month: dict[str, list[str]] = {}
    for month, line in _history_buf:
        by_month.setdefault(month, []).append(line)
    _history_buf.clear()

    written: list[str] = []
    for month, lines in sorted(by_month.items()):
        path = HISTORY_DIR / f"{month}.jsonl"
        try:
            HISTORY_DIR.mkdir(exist_ok=True)
            with path.open("a", encoding="utf-8") as fp:
                fp.write("\n".join(lines) + "\n")
            written.append(f"history/{month}.jsonl")
        except Exception as exc:
            print(f"[경고] 이력 저장 실패 ({month}): {exc}", flush=True)
    return written


def prune_history() -> list[str]:
    """보관 기간을 넘긴 월 파일을 지운다. 지운 경로를 돌려준다 (커밋에 태운다)."""
    if HISTORY_KEEP_MONTHS <= 0 or not HISTORY_DIR.exists():
        return []
    now = datetime.now(timezone(timedelta(hours=9)))
    # 이번 달을 포함해 HISTORY_KEEP_MONTHS개월을 남긴다.
    months = now.year * 12 + (now.month - 1) - (HISTORY_KEEP_MONTHS - 1)
    oldest = f"{months // 12:04d}-{months % 12 + 1:02d}"
    removed: list[str] = []
    for path in sorted(HISTORY_DIR.glob("*.jsonl")):
        if path.stem >= oldest:
            continue
        try:
            path.unlink()
            removed.append(f"history/{path.name}")
        except Exception as exc:
            print(f"[경고] 옛 이력 삭제 실패 ({path.name}): {exc}", flush=True)
    return removed


def load_alerted() -> dict:
    """job 재시작 시 이전 알림 상태 복원 — alerted 딕셔너리를 파일에서 로드."""
    try:
        if ALERTED_FILE.exists():
            return json.loads(ALERTED_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[경고] booking_alerted.json 읽기 실패: {e}", flush=True)
    return {}


def save_alerted(alerted: dict) -> bool:
    """alerted 딕셔너리를 파일에 저장. 내용이 바뀐 경우에만 True 반환."""
    try:
        new_content = json.dumps(alerted, ensure_ascii=False, indent=2) + "\n"
        old_content = ALERTED_FILE.read_text(encoding="utf-8") if ALERTED_FILE.exists() else ""
        if old_content == new_content:
            return False
        ALERTED_FILE.write_text(new_content, encoding="utf-8")
        return True
    except Exception as e:
        print(f"[경고] booking_alerted.json 저장 실패: {e}", flush=True)
        return False


# 다른 워크플로와 푸시가 겹쳐 튕겼을 때 다시 시도하는 횟수.
PUSH_RETRIES = 3


def commit_files(paths: list, message: str, label: str = "") -> bool:
    """지정한 파일을 main에 커밋/푸시. 실패해도 예외를 올리지 않는다.

    모니터 job과 자동예약 워커 job이 동시에 푸시할 수 있으므로 파일 소유를
    나눠 둔다 (모니터: booking_alerted/schedule_cache, 워커: auto_book_*).
    같은 파일을 양쪽이 건드리지 않는 한 rebase가 자동으로 합쳐진다.

    --autostash 필수: 이 함수는 한 번에 한 파일만 커밋하는데, 같은 회차에
    다른 데이터 파일(schedule_cache.json 등)이 이미 수정돼 있으면 rebase가
    "You have unstaged changes"로 거부한다.
    """
    label = label or ", ".join(paths)
    try:
        subprocess.run(["git", "config", "user.name", "github-actions[bot]"], check=True)
        subprocess.run(["git", "config", "user.email", "github-actions[bot]@users.noreply.github.com"], check=True)
        subprocess.run(["git", "add", *paths], check=True)
        if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
            return False
        # git이 stdout을 그대로 물려받아 찍으므로, 회차 머리글을 먼저 내보낸다
        # (조용한 회차에 커밋 로그만 머리글 없이 뜨는 것을 막는다).
        flush_round_header()
        subprocess.run(["git", "commit", "-m", message], check=True)
        # 다른 워크플로(프리세일·자동예약)가 같은 순간에 밀어 넣으면 push가
        # "cannot lock ref"로 튕긴다. 한 번 실패하고 마는 구조라 그 회차의 알림
        # 상태가 통째로 유실됐고(2026-08-17 16:58), 다음 job이 옛 상태로 시작해
        # 이미 보낸 자리를 다시 알린다. 최신 main 위로 다시 얹어 재시도한다.
        for attempt in range(1, PUSH_RETRIES + 1):
            subprocess.run(["git", "fetch", "origin"], check=True)
            subprocess.run(["git", "rebase", "--autostash", "origin/main"], check=True)
            if subprocess.run(["git", "push", "origin", "HEAD:main"]).returncode == 0:
                break
            if attempt == PUSH_RETRIES:
                print(f"[경고] {label} 푸시 {PUSH_RETRIES}회 실패 — 이번 회차 상태는 저장되지 않음",
                      flush=True)
                return False
            print(f"  [재시도] {label} 푸시 경합 ({attempt}/{PUSH_RETRIES})", flush=True)
            time.sleep(2 * attempt)
        print(f"  → {label} 커밋/푸시 완료", flush=True)
        return True
    except Exception as exc:
        subprocess.run(["git", "rebase", "--abort"], check=False, capture_output=True)
        print(f"[경고] {label} 커밋 실패: {exc}", flush=True)
        return False


def commit_alerted(extra_paths: list | tuple = ()) -> None:
    """booking_alerted.json(+이력 파일)을 저장소에 커밋/푸시.
    실패해도 모니터링에는 영향 없음.

    이력은 같은 커밋에 태운다. 따로 커밋하면 회차마다 커밋이 두 배가 되는데,
    두 파일 모두 같은 회차의 같은 사건을 적는 것이라 나눌 이유가 없다.

    auto_book_log.json은 자동예약 워커가 소유하므로 여기서 건드리지 않는다.
    """
    paths = ["booking_alerted.json", *extra_paths]
    label = "booking_alerted.json" + (f" 외 {len(extra_paths)}건" if extra_paths else "")
    commit_files(paths, "data: 알림 상태 저장 [skip ci]", label)


def publish_state(alerted: dict) -> None:
    """알림 상태와 쌓인 이력을 저장하고, 바뀐 게 있으면 커밋/푸시한다."""
    # 이력은 상태 파일과 같은 커밋에 실어 보낸다. 상태가 그대로여도 이력이
    # 쌓였으면 커밋한다 — 안 그러면 런이 끝날 때 그 줄이 통째로 사라진다.
    hist_paths = flush_history()
    if save_alerted(alerted) or hist_paths:
        commit_alerted(hist_paths)


def save_schedule_cache(cache: dict) -> bool:
    """schedule_cache.json 갱신. 내용이 바뀐 경우에만 True 반환."""
    try:
        old = json.loads(SCHEDULE_CACHE_FILE.read_text(encoding="utf-8")) if SCHEDULE_CACHE_FILE.exists() else {}
    except Exception:
        old = {}
    if old == cache:
        return False
    SCHEDULE_CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return True


def commit_schedule_cache() -> None:
    """변경된 schedule_cache.json을 저장소에 커밋/푸시 (실패해도 모니터링에는 영향 없음)"""
    commit_files(["schedule_cache.json"], "chore: 팝업 예약 가능 기간 캐시 갱신", "schedule_cache.json")


def run_reprobe_requests() -> int:
    """웹앱의 "운영 기간 초기화" 요청만 처리하고 끝나는 단발 실행 (reprobe 워크플로용).

    모니터 job이 돌지 않는 시간대에도 버튼이 동작하게 하는 경로다.
    모니터가 돌고 있으면 양쪽이 같은 결과를 쓰므로 중복 처리돼도 무해하다.
    """
    reqs = load_reprobe_requests(from_github=False)
    if not reqs:
        print("재탐색 요청 없음", flush=True)
        return 0

    cfg = load_monitors()
    # cache_key → 모니터 이름 (로그용)
    names: dict[str, str] = {}
    parsed_by_key: dict[str, dict] = {}
    for m in cfg.get("monitors", []):
        p = parse_naver_url(m.get("url", ""))
        if not p:
            continue
        k = f"{p['service_id']}_{p['biz_id']}_{p['item_id']}"
        parsed_by_key.setdefault(k, p)
        names.setdefault(k, m.get("name", k))

    try:
        cache = json.loads(SCHEDULE_CACHE_FILE.read_text(encoding="utf-8")) if SCHEDULE_CACHE_FILE.exists() else {}
    except Exception:
        cache = {}

    done = 0
    for key, requested_at in reqs.items():
        entry = cache.get(key, {})
        if not _reprobe_requested(entry, requested_at):
            print(f"  • {names.get(key, key)} — 이미 처리된 요청, 건너뜀", flush=True)
            continue
        parsed = parsed_by_key.get(key)
        if not parsed:
            print(f"  • {key} — monitors.json에 없는 항목, 건너뜀", flush=True)
            continue
        probed = probe_schedule_period(parsed)
        if not probed:
            print(f"  • {names.get(key, key)} — 조회 실패, 기존 캐시 유지", flush=True)
            continue
        probed = _merge_probed_period(entry, probed)
        old_range = f"{entry.get('available_start')}~{entry.get('available_end')}"
        cache[key] = probed
        done += 1
        print(f"  • {names.get(key, key)} 운영 기간: {old_range} → "
              f"{probed.get('available_start')}~{probed.get('available_end')}", flush=True)

    if done:
        save_schedule_cache(cache)
        commit_schedule_cache()
    print(f"재탐색 완료: {done}건", flush=True)
    return done


def main():
    if "--reprobe" in sys.argv:
        run_reprobe_requests()
        return

    cfg = load_monitors()
    ntfy_topic = os.environ.get("NTFY_TOPIC") or cfg.get("ntfy_topic", "")
    interval = _env_num("CHECK_INTERVAL_SEC", 30)
    loop_hours = _env_num("LOOP_HOURS", 5.5, float)
    monitors = cfg.get("monitors", [])

    active = [m for m in monitors if m.get("enabled", True)]
    if not active:
        print("활성화된 모니터링 항목 없음", flush=True)
        sys.exit(0)

    print(f"=== 모니터 시작 | 주기: {interval}초 | 최대: {loop_hours}시간 ===", flush=True)

    muted = [m.get("name", "?") for m in active if m.get("mute")]
    if muted:
        print(f"=== 알림 끔 🔕: {', '.join(muted)} — 감시·로그·재고 추적은 그대로 ===",
              flush=True)

    cache = build_schedule_cache(monitors)
    if save_schedule_cache(cache):
        commit_schedule_cache()

    # 보관 기간을 넘긴 이력 정리. 달이 바뀐 첫 런에서만 실제로 지울 게 생긴다.
    dropped = prune_history()
    if dropped:
        commit_files(dropped, f"chore: {HISTORY_KEEP_MONTHS}개월 지난 이력 정리",
                     f"이력 {len(dropped)}건 정리")

    # job 재시작 시 이전 알림 상태 복원 (중복 알림 방지)
    alerted = load_alerted()
    sync_auto_book_state(monitors, alerted)
    sync_login_items(monitors, alerted)

    # 재시작 시점에 항목마다 예약창을 미리 확인하던 단계가 있었지만, 그건 닫힘을
    # 2회 연속으로 확정하던 시절 첫 회차를 시드하려던 것이었다. 이제 첫 회차의
    # UrlGate가 한 번 확인으로 확정하므로, 브라우저를 항목 수만큼 미리 켤 이유가 없다.
    end_time = time.time() + loop_hours * 3600
    iteration = 0
    base_interval = interval    # 백오프에서 되돌아올 기준 주기
    clean_rounds = 0            # 속도 제한 없이 연달아 지난 회차 수
    watcher = NewItemWatcher()
    start_gate_worker()
    print(f"러너 IP: {runner_ip()}", flush=True)

    def on_tick() -> bool:
        # 대기 중에도 예약창 결과를 반영한다. 열림으로 바뀐 항목이 있으면 바로 다음
        # 회차로 가서 그 항목부터 본다 (자리 알림까지 이어지게).
        opened = drain_gate_results(alerted)
        if opened:
            watcher.known -= opened
            return True
        return False

    while time.time() < end_time:
        iteration += 1
        round_start = time.time()
        try:
            cfg = load_monitors(from_github=True)
            monitors = cfg.get("monitors", [])
            ntfy_topic = os.environ.get("NTFY_TOPIC") or cfg.get("ntfy_topic", "")
        except Exception as exc:
            print(f"[경고] monitors.json 읽기 실패, 이전 설정 유지: {exc}", flush=True)
        monitors = delete_ended_monitors(monitors)

        # 실행 도중 항목이 전부 꺼지면 남은 시간을 빈 채로 돌지 않고 끝낸다.
        # 다음 런은 워크플로의 감시 항목 확인 스텝에서 바로 멈추고(체인 중단),
        # 항목을 다시 켜면 monitors.json 푸시가 워크플로를 다시 띄운다.
        if not any(m.get("enabled", True) for m in monitors):
            print("활성화된 모니터링 항목 없음 — 감시 일시중지", flush=True)
            break

        remaining_min = (end_time - time.time()) / 60
        # 머리글은 예약만 해 둔다. 이 회차에 남길 게 하나도 없으면 머리글도 안 찍는다.
        set_round_header(f"--- [{iteration}회차] 남은 시간: {remaining_min:.1f}분 ---")
        # 별도 워크플로에서 돌고 있는 자동예약의 결과를 먼저 반영
        sync_auto_book_state(monitors, alerted)
        sync_login_items(monitors, alerted)
        global _rate_limit_hits
        _rate_limit_hits = 0
        try:
            check_all(watcher.reset(monitors), ntfy_topic, alerted, watcher,
                      publish=lambda: publish_state(alerted))
        except Exception as exc:
            print(f"[오류] check_all 예외: {exc}", flush=True)
        restart = decide_anon_restart(alerted)
        flush_block_notices(ntfy_topic)

        publish_state(alerted)
        if restart:
            # 워크플로의 '다음 실행 즉시 트리거' 스텝이 새 러너를 띄운다
            print("비로그인 접속 제한 — 새 실행으로 넘김", flush=True)
            break

        # 예약 오픈 정보는 감시에 쓰이지 않는 참고용 출력이라 첫 회차보다 뒤로 미룬다.
        # 시작하자마자 찍으면 항목 수만큼(항목당 수 초) 첫 확인이 늦어진다.
        if iteration == 1:
            print_startup_info(active)

        # 여기까지 아무것도 안 찍혔으면 이 회차는 통째로 조용히 지나간다.
        # 다만 감시가 멈춘 것과 구분되도록 가끔 한 줄은 남긴다.
        log_round_tick(iteration, remaining_min)

        # 속도 제한이 잡히면 주기를 한 칸 늘리고, 정상 회차가 이어지면 한 칸씩
        # 되돌린다. 종전에는 120초로 한 번 올리고 끝이라, 그 뒤로 제한이 계속되든
        # 풀리든 주기가 그대로였다.
        if _rate_limit_hits > 0:
            clean_rounds = 0
            stepped = backoff_up(interval)
            if stepped:
                interval = stepped
                msg = (f"[경고] API 속도 제한 {_rate_limit_hits}건 감지 "
                       f"→ 확인 주기를 {interval}초로 늘립니다")
                print(msg, flush=True)
                if ntfy_topic:
                    send_ntfy(ntfy_topic, "⚠️ 모니터 속도 제한 감지", msg, "")
            else:
                log_state("round:ratelimit",
                          f"  [경고] API 속도 제한 {_rate_limit_hits}건 — 주기 {interval}초 유지 (상한)",
                          sig="ratelimit-max", stamp=False)
        elif interval > base_interval:
            clean_rounds += 1
            if clean_rounds >= RATE_LIMIT_RECOVER_ROUNDS:
                interval = backoff_down(interval, base_interval)
                clean_rounds = 0
                msg = (f"[정보] {RATE_LIMIT_RECOVER_ROUNDS}회차 연속 정상 "
                       f"→ 확인 주기를 {interval}초로 되돌립니다")
                print(msg, flush=True)
                if interval == base_interval and ntfy_topic:
                    send_ntfy(ntfy_topic, "✅ 모니터 주기 복구", msg, "")

        wait = round_wait(interval, base_interval, time.time() - round_start)
        remaining = end_time - time.time()
        if remaining > wait:
            if wait > 0:
                watcher.sleep(wait, on_tick)    # 새 항목·예약창 열림이면 바로 다음 회차로
        else:
            break

    stop_gate_worker()
    print("=== 루프 종료 ===", flush=True)


if __name__ == "__main__":
    main()
