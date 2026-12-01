"""JTBの券は、予約期間の最終日のうちは配布中のまま、翌日から配布終了になる。"""

import unittest
from datetime import datetime
from unittest.mock import patch

import coupon_validator
import jtb_coupon_monitor

JST = jtb_coupon_monitor.JST
DOMESTIC = "2026/11/17(火) ～ 2026/12/1(火)"
OVERSEAS = "2026年11月17日(火)～2026年12月1日(火)"


def run(now, period, status="配布中", service="JTB"):
    """監視の判定と、そのあとの点検を実行と同じ順に通した配布状況を返す。"""
    coupon = {"id": "x", "category": "国内", "title": "t", "discount": "1,000円引",
              "booking_period": period, "stock_status": status}
    with patch.object(jtb_coupon_monitor, "datetime", wraps=datetime) as a, \
            patch.object(coupon_validator, "datetime", wraps=datetime) as b:
        a.now.return_value = b.now.return_value = now
        if service == "JTB":
            jtb_coupon_monitor.mark_expired_by_booking_period([coupon])
        coupon_validator.check_cross_field_consistency([coupon], service)
    return coupon["stock_status"]


class JTBLastDayTest(unittest.TestCase):
    def test_last_day_stays_active_until_midnight(self):
        for period in (DOMESTIC, OVERSEAS):
            for now in (datetime(2026, 12, 1, 0, 0, tzinfo=JST),
                        datetime(2026, 12, 1, 23, 59, tzinfo=JST)):
                self.assertEqual(run(now, period), "配布中")

    def test_next_day_is_ended(self):
        for period in (DOMESTIC, OVERSEAS):
            self.assertEqual(run(datetime(2026, 12, 2, 0, 0, tzinfo=JST), period), "配布終了")

    def test_sold_out_on_last_day_stays_ended(self):
        self.assertEqual(run(datetime(2026, 12, 1, 7, 0, tzinfo=JST), DOMESTIC, "配布終了"), "配布終了")

    def test_other_services_keep_current_rule(self):
        for service in ("HIS", "KNT"):
            self.assertEqual(
                run(datetime(2026, 12, 1, 7, 0, tzinfo=JST), DOMESTIC, service=service), "配布終了")


if __name__ == "__main__":
    unittest.main()
