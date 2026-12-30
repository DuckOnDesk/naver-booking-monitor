"""기간이 지난 팝업 자동 삭제 회귀 테스트. 네트워크는 대체 함수로 막는다.

사용법: python check_booking_ended_test.py
"""

import base64
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import check_booking as cb

fails: list = []


def check(cond, msg):
    print(f"    {'PASS' if cond else 'FAIL'} — {msg}", flush=True)
    if not cond:
        fails.append(msg)


NOW = datetime.now(timezone(timedelta(hours=9)))


def day(n):
    return (NOW + timedelta(days=n)).strftime("%Y-%m-%d")


TODAY = day(0)
URL = "https://m.booking.naver.com/booking/12/bizes/1/items/"


def item(n, **kw):
    return {"id": f"m{n}", "name": f"팝업{n}", "url": f"{URL}{n}", "enabled": True,
            "target_dates": [], **kw}


def entry(end, last_end, checked=NOW.isoformat()):
    return {"available_start": day(-9), "available_end": end, "last_end": last_end,
            "checked_at": checked}


def ended(e, **kw):
    return cb.ended_period(item(1, **kw), {"12_1_1": e} if e else {}, TODAY)


class Resp:
    def __init__(self, data=None, status=200):
        self.data, self.status = data, status

    def raise_for_status(self):
        if self.status >= 400:
            raise cb.requests.HTTPError(f"HTTP {self.status}")

    def json(self):
        return self.data


def run_delete(remote, seen, cache, put_status=200, token="t"):
    puts = []
    raw = base64.encodebytes(json.dumps({"account_names": {"1": "a"}, "monitors": remote},
                                        ensure_ascii=False).encode()).decode()
    saved = cb.requests.get, cb.requests.put, cb.load_schedule_cache
    env = {k: os.environ.pop(k, None) for k in ("GITHUB_TOKEN", "GH_TOKEN")}
    if token:
        os.environ["GITHUB_TOKEN"] = token
    cb.requests.get = lambda *a, **kw: Resp({"content": raw, "sha": "abc"})
    cb.requests.put = lambda *a, **kw: puts.append(kw["json"]) or Resp(status=put_status)
    cb.load_schedule_cache = lambda *a, **kw: cache
    try:
        left = cb.delete_ended_monitors(seen)
    finally:
        cb.requests.get, cb.requests.put, cb.load_schedule_cache = saved
        os.environ.pop("GITHUB_TOKEN", None)
        os.environ.update({k: v for k, v in env.items() if v is not None})
    return [m["id"] for m in left], puts


def main() -> int:
    print("1) 종료 판정")
    over = entry(None, day(-1))
    check(ended(over) == day(-1), "종료일이 지났고 남은 날짜가 없으면 종료")
    check(ended(over, enabled=False) == day(-1), "감시를 꺼 둔 항목도 종료")
    check(ended(over, target_dates=[f"{day(-1)} 10:00-11:00"]) == day(-1), "지난 감시 날짜는 무관")
    check(ended(entry(None, TODAY)) is None, "종료일 당일은 남긴다")
    check(ended(entry(None, day(5))) is None, "기간 중 매진 등으로 날짜가 비어도 남긴다")
    check(ended(entry(day(5), day(5))) is None, "기간이 연장되면 남긴다")
    check(ended(entry(None, None)) is None, "종료일을 본 적 없으면 남긴다")
    check(ended(entry(None, day(-1), (NOW - timedelta(days=1)).isoformat())) is None,
          "종료일 뒤에 다시 조회되기 전에는 남긴다")
    check(ended(None) is None, "캐시가 없으면 남긴다")
    check(ended(over, target_dates=[f"{day(3)} 10:00-11:00"]) is None, "앞으로의 감시 날짜가 있으면 남긴다")
    check(ended(over, auto_book={"enabled": True, "mode": "scheduled",
                                 "start_at": f"{day(2)}T18:00:00+09:00"}) is None,
          "예정된 자동예약이 있으면 남긴다")

    print("2) 재탐색 병합이 마지막 종료일을 기억한다")
    m = cb._merge_probed_period({"available_start": day(-9), "available_end": day(-1)},
                                {"available_start": None, "available_end": None})
    check(m["available_end"] is None and m["last_end"] == day(-1), f"종료일이 비면 직전 값 (실제: {m})")
    m = cb._merge_probed_period(m, {"available_start": None, "available_end": None})
    check(m["last_end"] == day(-1), "계속 비어도 유지")
    m = cb._merge_probed_period(m, {"available_start": TODAY, "available_end": day(7)})
    check(m["last_end"] == day(7), "다시 열리면 새 종료일")

    print("3) 삭제")
    cache = {"12_1_1": over, "12_1_2": entry(day(5), day(5))}
    both = [item(1), item(2)]
    left, puts = run_delete(both, both, cache)
    check(left == ["m2"] and len(puts) == 1, f"끝난 항목만 빠진다 (실제: {left})")
    new = json.loads(base64.b64decode(puts[0]["content"]))
    check([x["id"] for x in new["monitors"]] == ["m2"] and new["account_names"] == {"1": "a"},
          "저장본에서도 빠지고 다른 설정은 그대로")
    check(puts[0]["sha"] == "abc", "읽은 sha로 저장한다")
    _, puts = run_delete([*both, item(3)], both, cache)
    check([x["id"] for x in json.loads(base64.b64decode(puts[0]["content"]))["monitors"]] == ["m2", "m3"],
          "그 사이 추가된 항목은 보존")
    left, puts = run_delete([item(1, target_dates=[day(3)]), item(2)], both, cache)
    check(left == ["m1", "m2"] and not puts, "그 사이 사용자가 새 날짜를 걸었으면 남긴다")
    left, puts = run_delete([item(2)], both, cache)
    check(left == ["m2"] and not puts, "이미 지워졌으면 저장하지 않는다")
    left, _ = run_delete(both, both, cache, put_status=409)
    check(left == ["m1", "m2"], "저장이 겹치면(409) 그대로 두고 다음 회차로")
    left, puts = run_delete(both, both, cache, token="")
    check(left == ["m1", "m2"] and not puts, "토큰 없는 로컬 실행은 지우지 않는다")

    print(f"\n=== 실패 {len(fails)}건 ===", flush=True)
    for f in fails:
        print(f"  - {f}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
