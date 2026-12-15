"""새로 등록한 항목의 첫 재고는 회차가 끝나기 전에 재고 페이지로 올리는지 확인.

네트워크도 git도 건드리지 않는다 (대체 함수).

2026-12-15 듀오마트: 알림은 17:46:24에 나갔는데 상태 파일은 회차가 끝난 17:47:12에야
올라가, 알림을 보고 재고 페이지를 열어도 새 항목이 없었다.

사용법: python check_booking_publish_test.py
"""
import sys
from datetime import datetime, timedelta, timezone

import check_booking as cb

fails: list = []
DAY = (datetime.now(timezone(timedelta(hours=9))) + timedelta(days=3)).strftime("%Y-%m-%d")


def check(cond, msg):
    print(f"    {'PASS' if cond else 'FAIL'} — {msg}", flush=True)
    if not cond:
        fails.append(msg)


def item(n):
    return {"id": f"t{n}", "name": f"항목{n}", "target_dates": [DAY],
            "url": f"https://m.booking.naver.com/booking/6/bizes/1/items/{n}"}


def run(alerted, stocks, publish=True):
    """stocks: {상품번호: (재고, 예약)}. publish가 불린 시점까지 조회한 상품 목록들을 돌려준다."""
    seen, calls = [], []

    def avail(biz, item_id, *a, **k):
        seen.append(item_id)
        st, bk = stocks[item_id]
        day = {"dateKey": DAY, "isSaleDay": True, "stock": st, "bookingCount": bk,
               "hasBookableSlots": st > bk}
        return {"sale_start_date": None, "sale_end_date": None, "_all_summary": [day], "days": [day]}

    def slots(biz, item_id, sid, dk):
        st, bk = stocks[item_id]
        s = {"unitStartTime": f"{dk} 12:00:00", "unitStock": st, "unitBookingCount": bk}
        return {"queried": True, "total": 1, "times": ["12:00"] if st > bk else [],
                "all_slots": [s], "api_slot_count": 1}

    class Gate:
        closed = ended = known_closed = False
        consulted = True

        def __init__(self, *a, **k):
            pass

        def probe(self, *a, **k):
            pass

    cache = {f"6_1_{n}": {"available_start": DAY, "available_end": DAY,
                          "checked_at": datetime.now(timezone.utc).isoformat()} for n in stocks}
    fake = {"check_availability": avail, "fetch_slots": slots, "UrlGate": Gate,
            "fetch_calendar_day_status": lambda *a: True, "load_reprobe_requests": lambda *a: {},
            "send_ntfy": lambda *a: None, "_cache_entry_stale": lambda *a: False,
            "fetch_item_restrictions": lambda *a: {}, "drain_gate_results": lambda *a: set()}
    real = {k: getattr(cb, k) for k in fake}
    real_file = cb.SCHEDULE_CACHE_FILE

    class CacheFile:
        def exists(self):
            return True

        def read_text(self, **k):
            return cb.json.dumps(cache)

    try:
        for k, v in fake.items():
            setattr(cb, k, v)
        cb.SCHEDULE_CACHE_FILE = CacheFile()
        cb.check_all([item(n) for n in stocks], "", alerted,
                     publish=(lambda: calls.append(list(seen))) if publish else None)
    finally:
        for k, v in real.items():
            setattr(cb, k, v)
        cb.SCHEDULE_CACHE_FILE = real_file
        cb._history_buf.clear()
    return calls


def main() -> int:
    alerted: dict = {}
    print("1) 새 항목은 다음 항목을 보기 전에 올린다")
    calls = run(alerted, {"1": (5, 0), "2": (5, 5)})
    check(calls == [["1"], ["1", "2"]], f"항목마다 바로 올림 (매진이어도 첫 기록은 올림): {calls}")
    print("2) 그대로면 올리지 않는다")
    calls = run(alerted, {"1": (5, 0), "2": (5, 5)})
    check(calls == [], f"변화 없음: {calls}")
    alerted["t1:stock_at"] = alerted["t2:stock_at"] = "2026-01-01T00:00:00+09:00"
    print("3) 예약만 들어온 건 회차 끝 커밋에 맡긴다")
    calls = run(alerted, {"1": (5, 1), "2": (5, 5)})
    check(calls == [], f"예약 발생: {calls}")
    alerted["t1:stock_at"] = alerted["t2:stock_at"] = "2026-01-01T00:00:00+09:00"
    print("4) 이미 있던 항목의 취소표·재고 추가도 회차 끝에 맡기고, 새 항목만 바로 올린다")
    calls = run(alerted, {"2": (5, 4), "3": (5, 0), "1": (8, 1)})
    check(calls == [["2", "3"]], f"새 항목에서만 올림: {calls}")
    print("5) publish를 안 넘기면 아무것도 올리지 않는다")
    run({}, {"1": (5, 0)}, publish=False)
    check(True, "예외 없음")
    print(f"\n=== 실패 {len(fails)}건 ===")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
