"""クーポン台帳（ledger_export.py）の試験。"""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import ledger_export as le

ROOT = Path(__file__).resolve().parent


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(le.JST)


TIER_MAIN = {"id": "main", "label": "主力", "cadence_label": "毎日1〜2回", "allowed_hours": 36}
TIER_MID = {"id": "mid_priority", "label": "中堅・優先", "cadence_label": "週2回", "allowed_hours": 96}
TIER_PAUSED = {"id": "paused", "label": "休止・別枠", "cadence_label": "調べない", "allowed_hours": None}


def provider(**overrides):
    base = {
        "id": "sample",
        "label": "見本",
        "site_targets": ["welltrip"],
        "data_date": "2026-12-01",
        "official_fetched_at": "2026-12-01T07:00:00+09:00",
        "check_status": {"status": "success"},
        "legacy_used": False,
        "rows": [],
    }
    base.update(overrides)
    return base


def row(**overrides):
    base = {"ID": "c1", "タイトル": "見本の券", "配布状況": "配布中", "データ元": "official_page", "予約期間": ""}
    base.update(overrides)
    return base


class PeriodEndTest(unittest.TestCase):
    def test_formats_seen_in_the_dashboard(self):
        cases = {
            "2026/10/7(水) ～ 2026/12/15(火)": ("2026-12-15", ""),
            "～ 2026/11/30 12:00": ("2026-11-30", "12:00"),
            "2026-10-03 - 2026-11-14": ("2026-11-14", ""),
            "2026年9月4日(金)0:00～2026年11月12日(木)23:59": ("2026-11-12", "23:59"),
            "2026/11/20 10:00～2026/12/7 9:59": ("2026-12-07", "09:59"),
            "2026/12/1まで": ("2026-12-01", ""),
            "2026/10/7～12/15": ("2026-12-15", ""),
            "2026/12/20～1/10": ("2027-01-10", ""),
        }
        for text, (end_date, end_time) in cases.items():
            with self.subTest(text=text):
                self.assertEqual(le.parse_period_end(text), {"end_date": end_date, "end_time": end_time})

    def test_unreadable_or_start_only_is_empty(self):
        for text in ["", "なくなり次第終了", "2026/12/1～", "2026/12/15", "12/15まで"]:
            with self.subTest(text=text):
                self.assertEqual(le.parse_period_end(text), {"end_date": "", "end_time": ""})


class RowStatusTest(unittest.TestCase):
    def test_last_day_without_time_stays_active_until_midnight(self):
        target = row(予約期間="2026/11/1～2026/12/1")
        day = le.classify_row(target, provider(), TIER_MAIN, at("2026-12-01T23:30:00+09:00"))
        self.assertEqual(day["台帳の状態"], le.ACTIVE)
        next_day = le.classify_row(
            target,
            provider(data_date="2026-12-02", official_fetched_at="2026-12-02T00:00:00+09:00"),
            TIER_MAIN,
            at("2026-12-02T00:00:00+09:00"),
        )
        self.assertEqual(next_day["台帳の状態"], le.ENDED)

    def test_end_time_is_respected(self):
        target = row(予約期間="2026/11/20 10:00～2026/12/1 9:59")
        before = le.classify_row(target, provider(), TIER_MAIN, at("2026-12-01T09:59:30+09:00"))
        after = le.classify_row(target, provider(), TIER_MAIN, at("2026-12-01T10:00:00+09:00"))
        self.assertEqual(before["台帳の状態"], le.ACTIVE)
        self.assertEqual(after["台帳の状態"], le.ENDED)
        self.assertEqual(after["終わりの時刻"], "09:59")

    def test_sold_out_within_period_is_not_ended(self):
        # 2026-12-01 本人「品切れは終了しないにします」。期間内の品切れは配布中のまま、印を付ける
        target = row(配布状況="配布終了", 予約期間="2026/11/1～2026/12/31")
        result = le.classify_row(target, provider(), TIER_MAIN, at("2026-12-01T09:00:00+09:00"))
        self.assertEqual((result["台帳の状態"], result["品切れ"]), (le.ACTIVE, le.SOLD_OUT))
        last_day = le.classify_row(row(配布状況="配布終了", 予約期間="2026/11/1～2026/12/1"), provider(),
                                   TIER_MAIN, at("2026-12-01T23:00:00+09:00"))
        self.assertEqual(last_day["台帳の状態"], le.ACTIVE)

    def test_sold_out_after_period_is_ended(self):
        passed = provider(data_date="2027-01-01", official_fetched_at="2027-01-01T07:00:00+09:00")
        result = le.classify_row(row(配布状況="配布終了", 予約期間="2026/11/1～2026/12/31"), passed,
                                 TIER_MAIN, at("2027-01-01T09:00:00+09:00"))
        self.assertEqual((result["台帳の状態"], result["品切れ"]), (le.ENDED, ""))

    def test_ended_without_readable_period_stays_ended(self):
        result = le.classify_row(row(配布状況="配布終了", 予約期間=""), provider(), TIER_MAIN, at("2026-12-01T09:00:00+09:00"))
        self.assertEqual((result["台帳の状態"], result["品切れ"]), (le.ENDED, ""))

    def test_article_copy_is_unconfirmed(self):
        target = row(データ元="article_snapshot")
        result = le.classify_row(target, provider(), TIER_MAIN, at("2026-12-01T09:00:00+09:00"))
        self.assertEqual((result["台帳の状態"], result["未確認の理由"]), (le.UNCONFIRMED, le.REASON_COPY))

    def test_stale_data_is_unconfirmed(self):
        old = provider(data_date="2026-11-15", official_fetched_at="2026-11-15T07:00:00+09:00")
        result = le.classify_row(row(), old, TIER_MAIN, at("2026-12-01T09:00:00+09:00"))
        self.assertEqual((result["台帳の状態"], result["未確認の理由"]), (le.UNCONFIRMED, le.REASON_STALE))

    def test_fetch_without_judgement_does_not_refresh_rows(self):
        # 公式は今朝取得したが判定が待ち。券の中身は古い判定のままなので、古いと数える。
        waiting = provider(
            data_date="2026-11-09",
            official_fetched_at="2026-12-01T07:00:00+09:00",
            check_status={"status": "audit_pending"},
        )
        result = le.classify_row(row(), waiting, TIER_MID, at("2026-12-01T09:00:00+09:00"))
        self.assertEqual(result["未確認の理由"], le.REASON_STALE)

    def test_unchanged_page_keeps_rows_confirmed(self):
        same = provider(
            data_date="2026-11-20",
            official_fetched_at="2026-12-01T07:00:00+09:00",
            check_status={"status": "unchanged"},
        )
        result = le.classify_row(row(), same, TIER_MAIN, at("2026-12-01T09:00:00+09:00"))
        self.assertEqual(result["台帳の状態"], le.ACTIVE)

    def test_pending_row_and_paused_tier(self):
        pending = le.classify_row(row(配布状況="要確認"), provider(), TIER_MAIN, at("2026-12-01T09:00:00+09:00"))
        self.assertEqual(pending["未確認の理由"], le.REASON_PENDING)
        paused = le.classify_row(row(), provider(), TIER_PAUSED, at("2026-12-01T09:00:00+09:00"))
        self.assertEqual(paused["未確認の理由"], le.REASON_PAUSED)

    def test_missing_time_is_unconfirmed(self):
        blank = provider(data_date="", official_fetched_at="", check_status={})
        result = le.classify_row(row(), blank, TIER_MAIN, at("2026-12-01T09:00:00+09:00"))
        self.assertEqual(result["未確認の理由"], le.REASON_NO_TIME)


class AlertTest(unittest.TestCase):
    NOW = at("2026-12-01T09:00:00+09:00")

    def kinds(self, target, tier=TIER_MID):
        return [a["種類"] for a in le.provider_alerts(target, tier, self.NOW, 24)]

    def test_yomiuri_like_provider(self):
        # 5/20 に記事から写したデータ。公式は 11/2 に取得済みで、判定が止まっている。
        yomiuri = provider(
            data_date="2026-05-20",
            official_fetched_at="2026-11-02T09:11:48+09:00",
            check_status={"status": "baseline_pending", "failed_source_count": 0},
            legacy_used=True,
            rows=[row(データ元="article_snapshot")],
        )
        kinds = self.kinds(yomiuri)
        self.assertIn("判定の止まり", kinds)
        self.assertIn("許容時間の超過", kinds)
        self.assertIn("写しのデータ", kinds)
        stalled = [a for a in le.provider_alerts(yomiuri, TIER_MID, self.NOW, 24) if a["種類"] == "判定の止まり"][0]
        self.assertEqual(stalled["いつから"], "2026-11-02")

    def test_fresh_pending_is_not_stalled_yet(self):
        fresh = provider(check_status={"status": "audit_pending"})
        self.assertNotIn("判定の止まり", self.kinds(fresh))

    def test_fetch_error(self):
        broken = provider(check_status={"status": "error", "error": "timeout"})
        self.assertIn("取得の失敗", self.kinds(broken))

    def test_rows_waiting_for_judgement(self):
        waiting = provider(rows=[row(配布状況="要確認"), row(ID="c2")])
        alerts = le.provider_alerts(waiting, TIER_MAIN, self.NOW, 24)
        self.assertEqual([a["種類"] for a in alerts], ["判定待ちの券"])
        self.assertIn("1件", alerts[0]["内容"])

    def test_healthy_and_paused_have_no_alerts(self):
        self.assertEqual(self.kinds(provider(), TIER_MAIN), [])
        old = provider(data_date="2026-01-01", official_fetched_at="", check_status={"status": "error"})
        self.assertEqual(self.kinds(old, TIER_PAUSED), [])


class LedgerOutputTest(unittest.TestCase):
    def test_every_registry_provider_has_exactly_one_tier(self):
        registry = json.loads((ROOT / "config" / "provider_registry.json").read_text(encoding="utf-8"))
        ids = [item["id"] for item in registry["providers"]]
        mapping = le.tier_by_provider(le.load_tiers())
        self.assertEqual(sorted(ids), sorted(mapping))
        for tier in le.load_tiers()["tiers"]:
            self.assertIn("allowed_hours", tier)

    def test_provider_in_two_tiers_is_rejected(self):
        tiers = {"tiers": [dict(TIER_MAIN, provider_ids=["a"]), dict(TIER_MID, provider_ids=["a"])]}
        with self.assertRaises(ValueError):
            le.tier_by_provider(tiers)

    def test_provider_without_tier_is_rejected(self):
        tiers = {"tiers": [dict(TIER_MAIN, provider_ids=["a"])]}
        dashboard = {"generated_at": "x", "providers": [provider(id="a"), provider(id="b")]}
        with self.assertRaises(ValueError):
            le.build_ledger(dashboard, tiers, at("2026-12-01T09:00:00+09:00"))

    def test_index_and_small_files(self):
        tiers = {
            "stalled_after_hours": 24,
            "site_targets_add": {"a": ["yakushimafan"]},
            "tiers": [dict(TIER_MAIN, provider_ids=["a"]), dict(TIER_PAUSED, provider_ids=["b"])],
        }
        dashboard = {
            "generated_at": "2026-12-01 09:10 JST",
            "providers": [
                provider(id="a", rows=[row(), row(ID="c2", 配布状況="配布終了"), row(ID="c3", データ元="manual_master")]),
                provider(id="b", rows=[row()]),
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ledger"
            (out / "providers").mkdir(parents=True)
            (out / "providers" / "gone.json").write_text("{}", encoding="utf-8")
            index_path = le.write_ledger(dashboard, out, tiers, at("2026-12-01T09:00:00+09:00"))
            index = json.loads(index_path.read_text(encoding="utf-8"))
            self.assertEqual(index["会社の数"], 2)
            self.assertEqual(index["source_generated_at"], "2026-12-01 09:10 JST")
            first = index["会社"][0]
            self.assertEqual(first["件数"], {le.ACTIVE: 1, le.ENDED: 1, le.UNCONFIRMED: 1})
            self.assertEqual(first["対象サイト"], ["welltrip", "yakushimafan"])
            self.assertEqual(first["状態"], "点検漏れ")  # 写しのデータが1件ある
            self.assertEqual(index["会社"][1]["状態"], "休止")
            self.assertEqual(index["点検漏れの会社"], ["a"])
            self.assertFalse((out / "providers" / "gone.json").exists())
            detail = json.loads((out / "providers" / "a.json").read_text(encoding="utf-8"))
            self.assertEqual([r["台帳の状態"] for r in detail["券"]], [le.ACTIVE, le.ENDED, le.UNCONFIRMED])
            self.assertEqual(detail["券"][2]["未確認の理由"], le.REASON_COPY)
            self.assertEqual(detail["券"][0]["配布状況"], "配布中")  # 元の列は変えない


def campaign(**overrides):
    base = {"kind": "セール", "title": "一休の日セール！人気宿スペシャル", "discount": "",
            "period": "2026/12/1（火）12:00 から 2026/12/9（水）12:00 まで",
            "url": "https://www.ikyu.com/special/timesale_ikyu_sale/search", "evidence": "本人が開いたページ",
            "provider_id": "a", "provider": "見本", "source": "official", "as_of": "2026-12-06", "stale": False}
    base.update(overrides)
    return base


class CampaignTest(unittest.TestCase):
    """セール欄（flash.campaigns）を台帳の会社別データへ入れる（2026-12-06）。"""
    NOW = at("2026-12-06T15:00:00+09:00")

    def state(self, item, tier=TIER_MAIN):
        verdict = le.classify_campaign(item, tier, self.NOW)
        return verdict["台帳の状態"], verdict["未確認の理由"]

    def test_states(self):
        self.assertEqual(self.state(campaign()), (le.ACTIVE, ""))
        self.assertEqual(self.state(campaign(period="2026年11月19日(木)12:00〜12月1日(火)12:00")), (le.ENDED, ""))
        self.assertEqual(self.state(campaign(as_of="2026-12-02")), (le.UNCONFIRMED, le.REASON_STALE))
        self.assertEqual(self.state(campaign(stale=True)), (le.UNCONFIRMED, le.REASON_STALE))
        self.assertEqual(self.state(campaign(source="search_snapshot")), (le.UNCONFIRMED, le.REASON_COPY))
        self.assertEqual(self.state(campaign(as_of="")), (le.UNCONFIRMED, le.REASON_NO_TIME))
        self.assertEqual(self.state(campaign(), TIER_PAUSED), (le.UNCONFIRMED, le.REASON_PAUSED))

    def test_start_date(self):
        cases = {
            "2026/12/1（火）12:00 から 2026/12/9（水）12:00 まで": "2026-12-01",
            "2026年12月9日12:00〜2026年12月19日11:59": "2026-12-09",
            "予約 2026/12/27 24時まで ／ 2027/1/30 24時まで": "",
            "2026/12/1まで": "",
            "2027年1〜2月の5日、15日、25日の12:00〜24時間": "2027-01-05",
            "2027年3月の毎週金曜": "2027-03-01",
            "2027年1月まで": "",
            "2027年1月末まで": "",
            "2027年1月31日まで": "",
            "2027年1月31日(日)23:59まで": "",
        }
        for text, start in cases.items():
            with self.subTest(text=text):
                self.assertEqual(le.parse_period_start(text), start)
        self.assertEqual(le.classify_campaign(campaign(), TIER_MAIN, self.NOW)["始まりの日"], "2026-12-01")

    def test_id_does_not_change_with_period(self):
        self.assertEqual(le.campaign_id("a", campaign()), le.campaign_id("a", campaign(period="別の期間")))
        self.assertNotEqual(le.campaign_id("a", campaign()), le.campaign_id("a", campaign(kind="パックの券")))

    def test_campaigns_go_to_their_own_list(self):
        tiers = {"tiers": [dict(TIER_MAIN, provider_ids=["a", "b"])]}
        dashboard = {
            "generated_at": "2026-12-06 15:00 JST",
            "providers": [provider(id="a", rows=[row()]), provider(id="b", rows=[row()])],
            "flash": {"campaigns": [campaign(), campaign(kind="パックの券", title="JAL限定", provider_id="a"),
                                    campaign(provider_id="")]},
        }
        index, files = le.build_ledger(dashboard, tiers, self.NOW)
        self.assertEqual([r["カテゴリ"] for r in files["a"]["セール欄"]], ["セール", "パックの券"])
        self.assertEqual(len(files["a"]["券"]), 1)  # 券の一覧は変えない
        self.assertEqual(index["会社"][0]["件数"], files["b"]["件数"])  # 券の件数に混ぜない
        self.assertEqual(index["会社"][0]["セール欄の件数"], {le.ACTIVE: 2, le.ENDED: 0, le.UNCONFIRMED: 0})
        self.assertNotIn("セール欄", files["b"])
        self.assertNotIn("セール欄の件数", index["会社"][1])

    def test_kana_variant_titles_become_one_row(self):
        wrong = campaign(title="超PayPay祭 人気宿スぺシャル", url="https://example.com/sale")
        right = campaign(title="超PayPay祭 人気宿スペシャル", url="https://example.com/notice")
        pack = campaign(kind="パックの券", title="超PayPay祭 人気宿スペシャル")
        other = campaign(title="一休の日セール！人気宿スペシャル")
        grouped = le.campaign_rows({"flash": {"campaigns": [wrong, right, pack, other]}})
        titles = [(c["kind"], c["title"]) for c in grouped["a"]]
        self.assertEqual(titles, [("セール", "超PayPay祭 人気宿スペシャル"), ("パックの券", "超PayPay祭 人気宿スペシャル"),
                                  ("セール", "一休の日セール！人気宿スペシャル")])
        self.assertEqual(le.mixed_kana_count("一休の日セール！"), 0)


if __name__ == "__main__":
    unittest.main()
