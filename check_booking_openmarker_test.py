"""예약창 '열림' 판정 회귀 테스트 — 열림 표시가 보여야 열림.

2026-11-30 네스프레소: 10:41부터 /error/ type=InvalidBusiness로 닫혀 있다가 15:01 한 번만
'열림'(사유 없음)으로 읽혀 🎉 알림이 나갔고, 15:05 재확인에서 다시 InvalidBusiness.
예전 판정은 "닫힘 표시가 없으면 열림"이라, 페이지가 덜 떴거나 리다이렉트가 늦게 온
순간에 읽으면 열림이 됐다.

확인 내용 (브라우저 없이 가짜 페이지로):
  - 로딩 화면 → 늦게 /error/ 리다이렉트: 닫힘
  - 로딩 화면이 끝까지 이어짐: 열림이 아니라 모름(None)
  - 열림 표시(회차 선택·N매 예약 가능)가 보이면 열림
  - 열림 표시가 잠깐 보였다가 리다이렉트: 닫힘
  - 실측 문구가 열림 표시로 잡힌다

사용법: python check_booking_openmarker_test.py
"""

import os
import sys

os.environ["MONITOR_ANON"] = "1"
import check_booking as cb

cb.GATE_OPEN_WAIT_SEC = 1.5
fails: list = []
URL = "https://m.booking.naver.com/booking/12/bizes/502828/items/8144524"
ERR = "https://m.booking.naver.com/booking/12/bizes/502828/error/?type=InvalidBusiness"
OPEN_TEXT = "이전 페이지 네스프레소 예약하기 상세정보 1매 예약 가능 날짜와 회차를 선택해 주세요."
LOADING = "이전 페이지 네스프레소"


def check(cond, msg):
    print(f"    {'PASS' if cond else 'FAIL'} — {msg}", flush=True)
    if not cond:
        fails.append(msg)


class SeqPage:
    """읽을 때마다 정해진 순서대로 (url, 본문)이 바뀌는 가짜 페이지. 끝에 닿으면 마지막 상태 유지."""

    def __init__(self, seq):
        self.seq, self.i = seq, 0

    def _cur(self):
        return self.seq[min(self.i, len(self.seq) - 1)]

    @property
    def url(self):
        return self._cur()[0]

    def goto(self, *a, **k):
        pass

    def wait_for_timeout(self, ms):
        if ms <= 500:
            self.i += 1          # 폴링 한 번 = 다음 상태
        import time
        time.sleep(min(ms, 500) / 1000 / 10)

    def inner_text(self, _sel):
        return self._cur()[1]


def run(seq):
    page = SeqPage(seq)

    class Ctx:
        def add_cookies(self, c):
            pass

        def new_page(self):
            return page

        def close(self):
            pass

    class Browser:
        def is_connected(self):
            return True

        def new_context(self, **k):
            return Ctx()

    cb._browser_get = lambda: Browser()
    cb._monitor_bench.clear()
    cb._login_items.clear()
    return cb._playwright_check(URL)


def main() -> int:
    print("1) 로딩 화면 → 늦게 /error/ 리다이렉트 (네스프레소 11/30 15:01)")
    closed, reason = run([(URL, LOADING), (URL, LOADING), (ERR, "운영하지 않는 예매 페이지입니다.")])
    check(closed is True and "InvalidBusiness" in reason, f"닫힘으로 잡는다: {closed} {reason[:60]}")

    print("2) 로딩 화면이 끝까지 — 열림으로 보지 않는다")
    closed, reason = run([(URL, LOADING)])
    check(closed is None, f"모름(직전 상태 유지): {closed} {reason[:60]}")

    print("3) 열림 표시가 보이면 열림")
    closed, reason = run([(URL, LOADING), (URL, OPEN_TEXT)])
    check(closed is False and "열림 표시" in reason, f"{closed} {reason}")

    print("4) 열림 표시가 한 번 보였다가 바로 리다이렉트 — 닫힘")
    closed, reason = run([(URL, OPEN_TEXT), (ERR, "운영하지 않는 예매 페이지입니다.")])
    check(closed is True, f"{closed} {reason[:60]}")

    print("5) 닫힌 업체 페이지 문구는 열림 표시가 아니다")
    closed, reason = run([(URL, "해당 예약상품은 더 이상 예약할 수 없습니다. 이전 페이지 롯데타운")])
    check(closed is True, f"{closed} {reason[:60]}")

    print("6) 실측 열림 문구")
    for t in ("12. 1(화) 회차를 선택해 주세요.", "날짜와 회차를 선택해 주세요.", "1매 예약 가능",
              "날짜를 선택해주세요"):
        check(bool(cb._open_marker(t)), t)
    for t in ("운영하지 않는 예매 페이지입니다.", "이전 페이지 네스프레소 리뷰 113 지도", "예약하기"):
        check(not cb._open_marker(t), f"열림 아님: {t}")

    print()
    if fails:
        print(f"=== 실패 {len(fails)}건 ===")
        return 1
    print("=== 실패 0건 ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
