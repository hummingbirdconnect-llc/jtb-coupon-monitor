#!/usr/bin/env python3
"""券が0件の回の記録と、期間が過ぎた「要確認」の扱いの試験。"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import codex_audit_runner as runner
import ledger_export as le
import official_deal_monitor as monitor

URL = "https://www.example.com/coupons/"
TEXT = "お得なクーポンを配布中 ゲットのチャンスをお見逃しなく！"


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(le.JST)


def candidate(change_kind: str = "update") -> dict:
    return {
        "schema_version": 1,
        "candidate_id": "sample-1",
        "provider_id": "sample",
        "provider_label": "見本",
        "change_kind": change_kind,
        "content_hash": "h1",
        "data_dir": "official_coupon_data/sample",
        "official_domains": ["example.com"],
        "sources": [{"url": URL, "verification_result": "confirmed", "text": TEXT}],
        "previous_coupons": [],
    }


def result(**overrides) -> dict:
    base = {
        "schema_version": 1,
        "candidate_id": "sample-1",
        "provider_id": "sample",
        "recommendation": "draft",
        "priority": 80,
        "uncertainty_reasons": [],
        "no_active_deals": True,
        "deals": [],
    }
    base.update(overrides)
    return base


PREVIOUS = [
    {"id": "sample-a", "title": "配布中だった券", "stock_status": "配布中", "confidence": "high",
     "booking_period": "2026-11-25 - 2026-12-09", "detail_url": URL},
    {"id": "sample-b", "title": "終わっていた券", "stock_status": "配布終了", "confidence": "high",
     "booking_period": "2026-10-14 - 2026-10-28", "detail_url": URL},
]


class ConfirmedEmptyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_roots = (runner.ROOT, monitor.ROOT)
        runner.configure_root(self.root)
        monitor.configure_root(self.root)
        data = self.root / "official_coupon_data" / "sample"
        data.mkdir(parents=True)
        (data / "coupons_2026-11-15.json").write_text(
            json.dumps(PREVIOUS, ensure_ascii=False), encoding="utf-8"
        )

    def tearDown(self) -> None:
        runner.configure_root(self.old_roots[0])
        monitor.configure_root(self.old_roots[1])
        self.tmp.cleanup()

    def latest_rows(self) -> list[dict]:
        files = sorted((self.root / "official_coupon_data" / "sample").glob("coupons_*.json"))
        return json.loads(files[-1].read_text(encoding="utf-8"))

    def test_empty_page_is_recorded_and_active_rows_are_downgraded(self) -> None:
        outcome = runner.apply_candidate(candidate(), result())
        self.assertEqual(outcome["status"], "processed")
        self.assertTrue(outcome["confirmed_empty"])
        self.assertEqual(outcome["downgraded_ids"], ["sample-a"])
        self.assertFalse(outcome["wp_review_eligible"])
        rows = {row["id"]: row for row in self.latest_rows()}
        self.assertEqual(len(rows), 2)  # 券は消さない
        self.assertEqual(rows["sample-a"]["stock_status"], "要確認")
        self.assertEqual(rows["sample-b"]["stock_status"], "配布終了")  # 終了はそのまま
        state = json.loads(
            (self.root / "official_source_data" / "sample" / "state.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["last_audit_status"], "processed")
        self.assertEqual(state["processed_hash"], "h1")

    def test_without_the_flag_an_empty_draft_is_still_held(self) -> None:
        outcome = runner.apply_candidate(candidate(), result(no_active_deals=False))
        self.assertEqual(outcome["status"], "held")

    def test_first_run_or_uncertain_result_is_not_recorded_as_empty(self) -> None:
        self.assertEqual(runner.apply_candidate(candidate("baseline"), result())["status"], "held")
        unsure = result(uncertainty_reasons=["本文がほぼ空"])
        self.assertEqual(runner.apply_candidate(candidate(), unsure)["status"], "held")

    def test_dry_run_writes_nothing(self) -> None:
        outcome = runner.apply_candidate(candidate(), result(), dry_run=True)
        self.assertEqual(outcome["status"], "dry_run_validated")
        self.assertEqual(self.latest_rows(), PREVIOUS)


class PendingRowPeriodTest(unittest.TestCase):
    PROVIDER = {
        "id": "sample", "label": "見本", "site_targets": ["welltrip"],
        "data_date": "2026-12-01", "official_fetched_at": "2026-12-01T07:00:00+09:00",
        "check_status": {"status": "success"}, "rows": [],
    }
    TIER = {"id": "main", "label": "主力", "cadence_label": "毎日1〜2回", "allowed_hours": 36}
    NOW = "2026-12-01T09:00:00+09:00"

    def classify(self, period: str, provider: dict | None = None) -> dict:
        row = {"ID": "c1", "タイトル": "見本", "配布状況": "要確認", "データ元": "official_page", "予約期間": period}
        return le.classify_row(row, provider or self.PROVIDER, self.TIER, at(self.NOW))

    def test_pending_row_with_passed_period_becomes_ended(self) -> None:
        self.assertEqual(self.classify("2026-11-11 - 2026-11-25")["台帳の状態"], le.ENDED)

    def test_pending_row_inside_period_or_without_period_stays_unconfirmed(self) -> None:
        for period in ("2026-11-25 - 2026-12-09", "2026-12-01 - 2026-12-01", ""):
            outcome = self.classify(period)
            self.assertEqual(outcome["台帳の状態"], le.UNCONFIRMED, period)
            self.assertEqual(outcome["未確認の理由"], le.REASON_PENDING, period)

    def test_stale_provider_still_wins_over_the_period(self) -> None:
        stale = dict(self.PROVIDER, data_date="2026-11-01", check_status={"status": "audit_pending"})
        outcome = self.classify("2026-11-11 - 2026-11-25", stale)
        self.assertEqual(outcome["台帳の状態"], le.UNCONFIRMED)
        self.assertEqual(outcome["未確認の理由"], le.REASON_STALE)

    def test_alert_counts_only_rows_still_waiting(self) -> None:
        rows = [
            {"ID": "a", "配布状況": "要確認", "データ元": "official_page", "予約期間": "2026-11-11 - 2026-11-25"},
            {"ID": "b", "配布状況": "要確認", "データ元": "official_page", "予約期間": ""},
        ]
        alerts = le.provider_alerts(dict(self.PROVIDER, rows=rows), self.TIER, at(self.NOW), 24)
        waiting = [a for a in alerts if a["種類"] == "判定待ちの券"]
        self.assertEqual(len(waiting), 1)
        self.assertIn("1件", waiting[0]["内容"])


class JudgedFetchTest(unittest.TestCase):
    """取得の後で判定が済んだ回は、取得の時刻で確かめたと数える。"""

    TIER = {"id": "main", "label": "主力", "cadence_label": "毎日1〜2回", "allowed_hours": 36}
    NOW = "2026-12-05T09:00:00+09:00"

    def provider(self, judged_at: str) -> dict:
        return {
            "id": "sample", "label": "見本", "site_targets": ["yakushimafan"],
            "data_date": "2026-12-02", "official_fetched_at": "2026-12-05T06:45:00+09:00",
            "official_judged_at": judged_at,
            "check_status": {"status": "audit_pending"}, "rows": [],
        }

    def test_judged_fetch_keeps_the_provider_fresh(self) -> None:
        provider = self.provider("2026-12-05T06:45:00+09:00")
        self.assertEqual(le.provider_confirmed_at(provider), at("2026-12-05T06:45:00+09:00"))
        self.assertEqual(le.provider_alerts(provider, self.TIER, at(self.NOW), 24), [])

    def test_waiting_judgement_still_uses_the_data_date(self) -> None:
        provider = self.provider("")
        self.assertEqual(le.provider_confirmed_at(provider).date().isoformat(), "2026-12-02")
        kinds = [a["種類"] for a in le.provider_alerts(provider, self.TIER, at(self.NOW), 24)]
        self.assertIn("許容時間の超過", kinds)


if __name__ == "__main__":
    unittest.main()
