#!/usr/bin/env python3
"""航空会社のセール（ana・skymark）を台帳へ入れるための試験。"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import official_deal_monitor as monitor
from deal_audit_schema import _date_tokens_supported, validate_audit_result

ROOT = Path(__file__).resolve().parent
ANA_URL = "https://www.ana.co.jp/ja/jp/domestic/theme/timesale/sale/"
ANA_TEXT = (
    "国内線航空券タイムセール 販売期間：2026年11月13日（金）0:00～11月19日（木）23:59 "
    "搭乗期間：2027年1月4日（月）～3月27日（土） * ウェブサイト限定"
)


class RangeEndDateTest(unittest.TestCase):
    def test_end_date_inherits_year_of_range_start(self) -> None:
        self.assertTrue(_date_tokens_supported("2026-11-19", ANA_TEXT))
        self.assertTrue(_date_tokens_supported("2027-03-27", ANA_TEXT))

    def test_range_crossing_new_year_moves_to_next_year(self) -> None:
        text = "販売期間：2026年12月28日（月）12:00～1月5日（火）23:59"
        self.assertTrue(_date_tokens_supported("2027-01-05", text))
        self.assertFalse(_date_tokens_supported("2026-01-05", text))

    def test_date_outside_a_range_gets_no_year(self) -> None:
        text = "2026年11月13日に発表しました。次の発売は別のページで案内します。締切は11月19日です。"
        self.assertFalse(_date_tokens_supported("2026-11-19", text))

    def test_zero_padded_slash_date_is_accepted(self) -> None:
        text = "クーポン獲得・予約対象期間： 2026/11/25 ～ 2026/12/09"
        self.assertTrue(_date_tokens_supported("2026-12-09", text))
        self.assertTrue(_date_tokens_supported("2026-11-25", text))
        self.assertFalse(_date_tokens_supported("2026-12-08", text))

    def test_wrong_day_is_rejected(self) -> None:
        self.assertFalse(_date_tokens_supported("2026-11-20", ANA_TEXT))


class AirlineSaleAuditTest(unittest.TestCase):
    def test_sale_deal_with_year_less_end_passes_validation(self) -> None:
        candidate = {
            "candidate_id": "ana-test",
            "provider_id": "ana",
            "official_domains": ["ana.co.jp"],
            "sources": [{"url": ANA_URL, "verification_result": "confirmed", "text": ANA_TEXT}],
        }
        result = {
            "schema_version": 1,
            "candidate_id": "ana-test",
            "provider_id": "ana",
            "recommendation": "draft",
            "priority": 70,
            "uncertainty_reasons": [],
            "deals": [
                {
                    "title": "国内線航空券タイムセール",
                    "campaign_type": "sale",
                    "status": "active",
                    "classification": "conditional",
                    "discount": None,
                    "coupon_code": None,
                    "booking_start": "2026-11-13",
                    "booking_end": "2026-11-19",
                    "travel_start": "2027-01-04",
                    "travel_end": "2027-03-27",
                    "eligibility": "販売期間：2026年11月13日（金）0:00～11月19日（木）23:59。ウェブサイト限定",
                    "official_url": ANA_URL,
                    "evidence_quote": ANA_TEXT,
                    "confidence": "high",
                }
            ],
        }
        self.assertEqual(validate_audit_result(candidate, result), [])


class RedirectMarkerTest(unittest.TestCase):
    SOURCE = {
        "url": "https://www.skymark.co.jp/ja/campaign/sky_sale/index.html",
        "fetch_method": "html",
        "redirect_marks_absent": True,
        "purpose": "SKYセールの専用ページ",
    }

    def test_redirect_becomes_a_stable_absent_note(self) -> None:
        response = Mock(status_code=302, headers={"Location": "/ja/"})
        with patch.object(monitor.requests, "get", return_value=response) as get:
            first = monitor.fetch_official_source(self.SOURCE)
            second = monitor.fetch_official_source(self.SOURCE)
        self.assertTrue(first["ok"])
        self.assertEqual(first["fetch_method"], "redirect_marker")
        self.assertIn("https://www.skymark.co.jp/ja/ へ転送された", first["text"])
        self.assertIn("今は開かれていない", first["text"])
        self.assertEqual(first["text"], second["text"])
        self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_open_page_is_read_as_usual(self) -> None:
        body = "<html><body><main>" + "SKYセール 販売期間 2026年12月10日～12月14日 " * 20 + "</main></body></html>"
        response = Mock(status_code=200, headers={}, content=body.encode("utf-8"), encoding="utf-8", apparent_encoding="utf-8")
        with patch.object(monitor.requests, "get", return_value=response):
            result = monitor.fetch_official_source(self.SOURCE)
        self.assertTrue(result["ok"])
        self.assertEqual(result["fetch_method"], "html")
        self.assertIn("2026年12月10日", result["text"])

    def test_refusal_is_a_failure_and_is_not_retried(self) -> None:
        response = Mock(status_code=403, headers={})
        with patch.object(monitor.requests, "get", return_value=response) as get:
            result = monitor.fetch_official_source(self.SOURCE)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "HTTP 403")
        self.assertEqual(get.call_count, 1)


class CampaignTabTest(unittest.TestCase):
    def test_sale_leaves_the_tab_when_selling_ends_even_if_boarding_is_later(self) -> None:
        from datetime import date

        import generate_dashboard as dashboard

        item = {
            "booking_period": "2026-11-13 - 2026-11-19",
            "period": "2026-11-13 - 2026-11-19 ／ 2027-01-04 - 2027-03-27",
        }
        self.assertFalse(dashboard.campaign_item_is_over(item, date(2026, 11, 19)))
        self.assertTrue(dashboard.campaign_item_is_over(item, date(2026, 11, 20)))

    def test_row_without_booking_period_keeps_the_old_rule(self) -> None:
        from datetime import date

        import generate_dashboard as dashboard

        item = {"booking_period": "", "period": "2026-10-25 - 2027-03-27"}
        self.assertFalse(dashboard.campaign_item_is_over(item, date(2026, 12, 2)))
        self.assertTrue(dashboard.campaign_item_is_over(item, date(2027, 3, 28)))


class AirlineRegistryTest(unittest.TestCase):
    def test_airlines_use_plain_html_only_and_have_a_tier(self) -> None:
        registry = json.loads((ROOT / "config" / "provider_registry.json").read_text(encoding="utf-8"))
        tiers = json.loads((ROOT / "config" / "ledger_tiers.json").read_text(encoding="utf-8"))
        by_id = {provider["id"]: provider for provider in registry["providers"]}
        tiered = {pid for tier in tiers["tiers"] for pid in tier["provider_ids"]}
        for provider_id in ("ana", "skymark"):
            provider = by_id[provider_id]
            self.assertIn(provider_id, tiered)
            self.assertEqual(provider["site_targets"], ["yakushimafan"])
            self.assertIs(provider["discovery"], False)
            for source in provider["official_sources"]:
                self.assertEqual(source["fetch_method"], "html")
                host = source["url"].split("/")[2]
                self.assertTrue(any(host.endswith(domain) for domain in provider["official_domains"]))


if __name__ == "__main__":
    unittest.main()
