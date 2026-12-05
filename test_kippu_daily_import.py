#!/usr/bin/env python3
"""割引きっぷを一覧の4つの置き場へ取り込む試験（2026-12-05 本人「おすすめどおりで」）。"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import generate_dashboard
import import_kippu_daily as kippu
import provider_check_runner as runner

ROOT = Path(__file__).resolve().parent
KIPPU_IDS = ("kippu_jr", "kippu_ferry", "kippu_air", "kippu_package")


def write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def record(**overrides: object) -> dict:
    base = {
        "coupon_id": "jr-central-winter-freepass-20261127",
        "provider": "kippu",
        "company": "JR東海",
        "title": "ＪＲ東海☆冬の乗り放題きっぷ",
        "discount": "おとな3,900円／こども1,900円",
        "conditions": "EXサービスで新幹線を予約・購入済みの方。／利用期間 2026年12月12日(土)から2027年1月12日(火)まで",
        "reservation_period": "2026年11月27日(金)から2027年1月11日(月・祝)まで",
        "usage_period": "2026年12月12日(土)から2027年1月12日(火)まで",
        "valid_until": "2027-01-11",
        "valid_until_basis": "sale_end",
        "official_url": "https://railway.jr-central.co.jp/tickets/winter-freepass/",
        "link": "https://railway.jr-central.co.jp/tickets/winter-freepass/",
        "checked_date": "2026-12-05",
        "verification_status": "live",
        "category": "kippu",
        "source": "kippu-daily",
        "kippu_group": "jr",
        "source_id": "jr_central",
        "found_url": "https://railway.jr-central.co.jp/tickets/winter-freepass/",
        "note": "ＪＲ東海☆冬の乗り放題きっぷ。おとな3,900円",
    }
    base.update(overrides)
    return base


def queue(day: str, *items: dict) -> dict:
    return {
        "schema": "X_QUEUE_EXTRA/1",
        "day": day,
        "generated_at": f"{day}T07:39:32+09:00",
        "source": "kippu-daily",
        "coupons": list(items),
        "kippu_appended_at": f"{day}T07:39:32+09:00",
    }


class KippuImportCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        registry = read_json(ROOT / "config" / "provider_registry.json")
        write_json(self.root / "config" / "provider_registry.json", registry)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def queue_file(self, day: str, *items: dict) -> Path:
        path = self.root / "in" / f"x-queue-extra-{day.replace('-', '')}.json"
        write_json(path, queue(day, *items))
        return path

    def rows(self, provider_id: str, day: str) -> list[dict]:
        return read_json(self.root / "official_coupon_data" / provider_id / f"coupons_{day}.json")

    def change_log(self, provider_id: str) -> list[dict]:
        return read_json(self.root / "official_coupon_data" / provider_id / "change_log.json")


class GroupingAndIdTest(KippuImportCase):
    def test_same_kippu_with_a_new_collector_id_and_url_stays_one_row(self) -> None:
        # 収集側のIDとURLは日によって変わる。商品名と終わる日が同じなら同じ行にする。
        kippu.run(self.root, [self.queue_file("2026-12-04", record())])
        kippu.run(self.root, [self.queue_file("2026-12-05", record(
            coupon_id="jrcentral-winter-freepass-20261127",
            official_url="https://jr-central.co.jp/news/release/_pdf/000046147.pdf",
        ))])
        rows = self.rows("kippu_jr", "2026-12-05")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["first_seen"], "2026-12-04")
        self.assertEqual(rows[0]["last_verified"], "2026-12-05")
        self.assertEqual(rows[0]["detail_url"], "https://jr-central.co.jp/news/release/_pdf/000046147.pdf")
        self.assertEqual([item["type"] for item in self.change_log("kippu_jr")], ["新規"])

    def test_title_written_two_ways_for_the_same_kippu_stays_one_row(self) -> None:
        # 終わる日が同じで、片方の名前がもう片方に含まれる・波線とダッシュだけ違う → 同じ行
        kippu.run(self.root, [self.queue_file("2026-12-03",
                                              record(title="冬の早得21【仙台－名古屋・2等】", valid_until="2026-12-25"))])
        kippu.run(self.root, [self.queue_file("2026-12-04",
                                              record(title="冬の早得21【仙台～名古屋・2等】", valid_until="2026-12-25"))])
        kippu.run(self.root, [self.queue_file("2026-12-05", record(title="冬の早得21", valid_until="2026-12-25"))])
        rows = self.rows("kippu_jr", "2026-12-05")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "冬の早得21")
        self.assertEqual(rows[0]["first_seen"], "2026-12-03")
        self.assertEqual(len(self.change_log("kippu_jr")), 1)

    def test_different_kippu_with_similar_names_stay_apart(self) -> None:
        kippu.run(self.root, [self.queue_file(
            "2026-12-05",
            record(title="大人の休日パス スペシャル【JR東日本エリア】", valid_until="2026-12-30"),
            record(title="大人の休日パス スペシャル【JR北海道エリア】", valid_until="2026-12-30"),
            record(title="かみくるパス【1日乗車券】", valid_until="2026-12-27"),
            record(title="かみくるパス", valid_until="2026-12-26"),
        )])
        self.assertEqual(len(self.rows("kippu_jr", "2026-12-05")), 4)

    def test_each_group_goes_to_its_own_place(self) -> None:
        result = kippu.run(self.root, [self.queue_file(
            "2026-12-05",
            record(),
            record(title="新春の早得21", company="太平洋フェリー", kippu_group="ferry",
                   source_id="taiheiyo_ferry", valid_until="2027-03-02",
                   official_url="https://www.taiheiyo-ferry.co.jp/news/hayatoku21/"),
            record(title="ソラシドスペシャル", company="ソラシドエア", kippu_group="air",
                   source_id="solaseed", valid_until="2026-12-13",
                   official_url="https://www.solaseedair.jp/campaign/special/"),
        )])
        self.assertEqual(result["providers"]["kippu_jr"]["active"], 1)
        self.assertEqual(result["providers"]["kippu_ferry"]["active"], 1)
        self.assertEqual(result["providers"]["kippu_air"]["active"], 1)
        self.assertEqual(result["providers"]["kippu_package"]["active"], 0)
        air = self.rows("kippu_air", "2026-12-05")[0]
        self.assertEqual(air["type"], "sale")
        self.assertEqual(air["category"], "ソラシドエア")
        self.assertEqual(self.rows("kippu_jr", "2026-12-05")[0]["type"], "kippu")

    def test_ana_and_skymark_are_left_to_their_own_rows(self) -> None:
        result = kippu.run(self.root, [self.queue_file(
            "2026-12-05",
            record(title="ANAタイムセール", kippu_group="air", source_id="ana",
                   official_url="https://www.ana.co.jp/ja/jp/domestic/theme/timesale/sale/"),
            record(title="SKYセール", kippu_group="air", source_id="skymark",
                   official_url="https://www.skymark.co.jp/ja/campaign/sky_sale/index.html"),
        )])
        self.assertEqual(result["providers"]["kippu_air"]["active"], 0)
        self.assertEqual(len(result["dropped"]), 2)
        self.assertTrue(all("専用の行" in item["reason"] for item in result["dropped"]))

    def test_package_already_listed_by_jr_tokai_tours_is_not_repeated(self) -> None:
        tours = next(p for p in kippu.load_registry(self.root) if p["id"] == "jr_tokai_tours")
        write_json(self.root / tours["data_dir"] / "coupons_2026-12-04.json", [
            {"id": "t-1", "title": "ぷらっとこだま", "detail_url": "https://www.jrtours.co.jp/kodama/"},
        ])
        result = kippu.run(self.root, [self.queue_file(
            "2026-12-05",
            record(title="ぷらっとこだま", company="JR東海ツアーズ", kippu_group="package",
                   source_id="jr_tokai_tours", official_url="https://www.jrtours.co.jp/kodama/index.html"),
            record(title="ずらし旅", company="JR東海ツアーズ", kippu_group="package",
                   source_id="jr_tokai_tours", official_url="https://www.jrtours.co.jp/zurashi/"),
        )])
        self.assertEqual(result["providers"]["kippu_package"]["active"], 1)
        self.assertEqual(self.rows("kippu_package", "2026-12-05")[0]["title"], "ずらし旅")
        self.assertIn("詳細URLが同じ", result["dropped"][0]["reason"])

    def test_off_domain_missing_items_and_other_sources_are_not_imported(self) -> None:
        result = kippu.run(self.root, [self.queue_file(
            "2026-12-05",
            record(title="他社のまとめ", official_url="https://example.com/kippu/"),
            record(title="値段なし", discount=""),
            record(title="期限切れ", valid_until="2026-12-01"),
            record(title="X由来の候補", source="article-update-cycle"),
            record(title="PR TIMES の本文", official_url="https://prtimes.jp/main/html/rd/p/000000012.000017557.html"),
        )])
        reasons = {item["title"]: item["reason"] for item in result["dropped"]}
        self.assertIn("公式ドメイン", reasons["他社のまとめ"])
        self.assertIn("値段", reasons["値段なし"])
        self.assertIn("過ぎている", reasons["期限切れ"])
        self.assertEqual(result["other_source"], 1)
        self.assertEqual([row["title"] for row in self.rows("kippu_jr", "2026-12-05")], ["PR TIMES の本文"])


class CarryOverTest(KippuImportCase):
    def test_rows_stay_until_their_end_then_end_and_finally_leave(self) -> None:
        kippu.run(self.root, [self.queue_file(
            "2026-12-05",
            record(title="休日乗り放題きっぷ", valid_until="2026-12-06"),
            record(),
        )])
        # 受け渡しファイルが無い日も、前の日の行を持ち越す
        result = kippu.run(self.root, [], day=date(2026, 12, 6))
        self.assertEqual(result["providers"]["kippu_jr"]["active"], 2)
        result = kippu.run(self.root, [], day=date(2026, 12, 7))
        self.assertEqual(result["providers"]["kippu_jr"]["active"], 1)
        rows = {row["title"]: row for row in self.rows("kippu_jr", "2026-12-07")}
        self.assertEqual(rows["休日乗り放題きっぷ"]["stock_status"], "配布終了")
        self.assertEqual(rows["ＪＲ東海☆冬の乗り放題きっぷ"]["stock_status"], "配布中")
        self.assertEqual(
            [(item["date"], item["type"]) for item in self.change_log("kippu_jr")],
            [("2026-12-05", "新規"), ("2026-12-05", "新規"), ("2026-12-07", "配布終了")],
        )
        kippu.run(self.root, [], day=date(2026, 12, 14))
        self.assertEqual(len(self.rows("kippu_jr", "2026-12-14")), 1)

    def test_several_days_at_once_keep_each_days_events(self) -> None:
        first = self.queue_file("2026-12-03", record(title="A", valid_until="2026-12-04"))
        second = self.queue_file("2026-12-05", record(title="B"))
        kippu.run(self.root, [second, first])
        log = [(item["date"], item["type"], item["title"]) for item in self.change_log("kippu_jr")]
        self.assertEqual(log, [("2026-12-03", "新規", "A"), ("2026-12-05", "新規", "B"), ("2026-12-05", "配布終了", "A")])
        self.assertFalse((self.root / "official_coupon_data" / "kippu_jr" / "coupons_2026-12-03.json").exists())

    def test_running_the_same_day_twice_adds_nothing(self) -> None:
        path = self.queue_file("2026-12-05", record())
        kippu.run(self.root, [path])
        kippu.run(self.root, [path])
        self.assertEqual(len(self.rows("kippu_jr", "2026-12-05")), 1)
        self.assertEqual(len(self.change_log("kippu_jr")), 1)

    def test_dry_run_writes_nothing(self) -> None:
        result = kippu.run(self.root, [self.queue_file("2026-12-05", record())], dry_run=True)
        self.assertEqual(result["providers"]["kippu_jr"]["new"], 1)
        self.assertFalse((self.root / "official_coupon_data").exists())
        self.assertFalse((self.root / "provider_check_data").exists())

    def test_check_record_marks_the_day_and_whether_anything_was_verified(self) -> None:
        kippu.run(self.root, [self.queue_file("2026-12-05", record())])
        jr = read_json(self.root / "provider_check_data" / "kippu_jr" / "latest.json")
        ferry = read_json(self.root / "provider_check_data" / "kippu_ferry" / "latest.json")
        self.assertEqual(jr["check_type"], "official_page_candidate")
        self.assertEqual(jr["data_date"], "2026-12-05")
        self.assertEqual(jr["status"], "success")
        self.assertEqual(jr["official_fetched_at"], "2026-12-05T07:39:32+09:00")
        self.assertEqual(ferry["status"], "unchanged")
        self.assertEqual(ferry["official_fetched_at"], "")


class DashboardAndRunnerTest(KippuImportCase):
    def test_dashboard_shows_kippu_as_fresh_campaign_rows(self) -> None:
        kippu.run(self.root, [self.queue_file("2026-12-05", record())])
        provider = next(p for p in generate_dashboard.load_registry() if p["id"] == "kippu_jr")
        with mock.patch.multiple(
            generate_dashboard,
            ROOT=self.root,
            CHECK_STATUS_ROOT=self.root / "provider_check_data",
        ):
            payload = generate_dashboard.build_provider_payload(provider, {})
        row = payload["rows"][0]
        self.assertEqual(row["種別"], "割引きっぷ")
        self.assertEqual(row["配布状況"], "配布中")
        self.assertEqual(row["カテゴリ"], "JR東海")
        self.assertEqual(row["予約期間"], "2026年11月27日(金)から2027年1月11日(月・祝)まで")
        self.assertEqual(payload["coverage_label"], "朝の収集（公式で確認済み）の取り込み")
        self.assertEqual(payload["monitor_mode"], "常時（Mac）")
        self.assertIn("import_kippu_daily.py", payload["manual_gh_command"])
        self.assertEqual(payload["data_date"], "2026-12-05")
        self.assertEqual(payload["freshness_status"], "fresh")
        logs = payload["logs"]
        self.assertEqual(logs[0]["_kind"], "new")

    def test_runner_never_fetches_kippu_places(self) -> None:
        registry = runner.load_registry()
        for scope in ("due", "daily", "all", "on_demand", "jp_mac"):
            selected = {p["id"] for p in runner.select_providers(registry, scope, "", date(2026, 12, 5))}
            self.assertFalse(selected & set(KIPPU_IDS), scope)
        with self.assertRaises(SystemExit):
            runner.select_providers(registry, "all", "kippu_jr")

    def test_registry_has_four_places_with_a_tier_and_no_overlap(self) -> None:
        registry = read_json(ROOT / "config" / "provider_registry.json")["providers"]
        tiers = read_json(ROOT / "config" / "ledger_tiers.json")["tiers"]
        tiered = {pid for tier in tiers for pid in tier["provider_ids"]}
        by_id = {p["id"]: p for p in registry}
        groups = set()
        for provider_id in KIPPU_IDS:
            provider = by_id[provider_id]
            self.assertIn(provider_id, tiered)
            self.assertEqual(provider["coverage_status"], "external_daily")
            self.assertIs(provider["discovery"], False)
            self.assertTrue(provider["data_dir"].startswith("official_coupon_data/"))
            groups.add(provider["kippu_group"])
        self.assertEqual(groups, {"jr", "ferry", "air", "package"})
        air_domains = by_id["kippu_air"]["official_domains"]
        self.assertNotIn("ana.co.jp", air_domains)
        self.assertNotIn("skymark.co.jp", air_domains)


if __name__ == "__main__":
    unittest.main()
