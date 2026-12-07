"""판매 일정에서 빠진 날짜의 재고 스냅샷 정리 회귀 테스트.

2026-12-07 티파니앤코: 판매 일정이 12/20까지로 줄었는데 12/21~23 스냅샷(12/1 기준
'잔여 5~6')이 그대로 남아, 재고 페이지는 자리 있음, 예약 페이지는 날짜 없음이었다.

사용법: python check_booking_stalestock_test.py
"""
import sys
import check_booking as cb

fails = []


def check(cond, msg):
    print(f"    {'PASS' if cond else 'FAIL'} — {msg}")
    if not cond:
        fails.append(msg)


def main() -> int:
    snap = {"11:00": [1, 0]}
    alerted = {
        "t1:2026-12-06:stock": snap,              # 지난 날짜 — 여기서는 안 건드림 (prune_stock_records 몫)
        "t1:2026-12-20:stock": snap, "t1:2026-12-20:scope": "",
        "t1:2026-12-21:stock": snap, "t1:2026-12-21:scope": "",
        "t1:2026-12-23:stock": snap,
        "t1:stock_at": "2026-12-07T15:30:02+09:00",
        "t2:2026-12-21:stock": snap,              # 다른 항목은 그대로
    }
    live = [f"2026-12-{d:02d}" for d in range(7, 21)]
    dropped = cb.drop_stale_stock(alerted, "t1", "티파니", live, "2026-12-07")
    check(dropped == ["2026-12-21", "2026-12-23"], f"빠진 날짜만 정리: {dropped}")
    check("t1:2026-12-21:scope" not in alerted, "감시 범위 기록도 같이 정리")
    check("t1:2026-12-20:stock" in alerted, "판매 중인 날짜는 유지")
    check("t1:2026-12-06:stock" in alerted, "지난 날짜는 건드리지 않음")
    check("t2:2026-12-21:stock" in alerted and "t1:stock_at" in alerted, "다른 항목·기타 키 유지")

    # 다시 판매로 잡히면 처음 보는 날처럼 — 변동 알림 없이 새 스냅샷
    sent = cb.note_stock_change(alerted, "t1", "2026-12-21", "티파니", "12-21(월)", "u",
                                [{"unitStartTime": "2026-12-21 11:00:00", "unitStock": 1,
                                  "unitBookingCount": 1}], "15:40", False)
    check(not sent, f"돌아온 날짜는 변동 알림 없음: {sent}")
    check(alerted.get("t1:2026-12-21:stock") == {"11:00": [1, 1]}, "새 스냅샷 저장")
    print()
    print("=== 실패 0건 ===" if not fails else f"=== 실패 {len(fails)}건 ===")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
