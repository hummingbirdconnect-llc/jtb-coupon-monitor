#!/usr/bin/env python3
"""HISの「掲載ページ → リンク」の表の試験（2026-11-28 本人決定）。

設計 vault_box/vault/sessions/his-page-links-dashboard-design-20261128.md の「試験の期待値」:
- 詳細URLがクーポン一覧の券 → 一覧ページ用のリンク（サイト別）が出る。
- 詳細URLが中四国LINEのページの券 → LINEのページ用のリンクが出る。
- 表に無いページの券 → 空で「未設定」と数えられる。分類・語の決まりへは戻らない。
- 屋久島ファン用とウェルトリップ用で、違う番号が出る。

リンクはすべて試験用の作り物。
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import affiliate_links
import generate_dashboard
import his_extra_pages

LIST_URL = "https://www.his-j.com/campaign/shisaku/"
LINE_URL = "https://www.his-j.com/coupon/chugoku/coupon_line_chugoku.html"
LIST_YF = "https://t.afi-b.com/visit.php?a=TEST-list-yf&p=YF"
LIST_WT = "https://t.afi-b.com/visit.php?a=TEST-list-wt&p=WT"
LINE_YF = "https://t.afi-b.com/visit.php?a=TEST-line-yf&p=YF"
LINE_WT = "https://t.afi-b.com/visit.php?a=TEST-line-wt&p=WT"
CATEGORY_LINK = "https://t.afi-b.com/visit.php?a=TEST-category&p=OLD"
KEYWORD_LINK = "https://t.afi-b.com/visit.php?a=TEST-keyword&p=OLD"

CONFIG = {
    # 従来の分類・語の決まり（HISでは使わないことを確かめる）
    "category_links": {"海外ツアー": {"url": CATEGORY_LINK}, "海外その他": {"url": CATEGORY_LINK}, "default": {"url": CATEGORY_LINK}},
    "keyword_overrides": [{"keyword": "韓国", "url": KEYWORD_LINK}],
    "page_links": [
        {"page_url": LIST_URL, "page_name": "HISクーポン一覧", "links": {"yakushimafan": LIST_YF, "welltrip": LIST_WT}},
        {"page_url": LINE_URL + "?utm=x", "page_name": "HIS中四国発 LINE新規会員限定クーポン", "links": {"yakushimafan": LINE_YF, "welltrip": LINE_WT}},
    ],
}
HIS = {"id": "his", "label": "HIS", "data_dir": "his_coupon_data"}

LINE_HTML = """
<html><head><title>LINE新規会員限定クーポン【HIS中四国発】</title></head><body>
<section class="hwiCoupon" id="couponArea"><h3>中四国発着<br>飛行機利用海外ツアークーポン</h3>
<div class="blue"><h4 class="coupon-title"><small>1名様の旅行代金</small>20万円以上
<p class="discount"><img alt="3,000円引(1グループあたり)" src="a.png"></p>
<div class="couponDetail"><p class="date">予約期間<br> 2025/04/01 10:00～2027/03/31 23:59</p>
<div class="idBox"><p class="idText"><b id="a">CHU3TESTCODEAAA</b></p></div>
<!--<div class="idBox"><p class="idText"><b>CHUSTORE3000</b></p></div>--></div></h4></div>
<div class="blue"><h4 class="coupon-title"><small>1名様の旅行代金</small>5万円以上
<p class="discount"><img alt="1,000円引(1グループあたり)" src="b.png"></p>
<div class="couponDetail"><p class="date">予約期間<br> 2025/04/01 10:00～2027/03/31 23:59</p>
<div class="idBox"><p class="idText"><b id="b">CHU1TESTCODEBBB</b></p></div></div></h4></div>
</section>
<ul><li>LINE登録された方のみ割引適用されます。</li></ul>
</body></html>
"""


def row_for(coupon, config=CONFIG, table=None):
    return generate_dashboard.format_coupon_row(coupon, HIS, "coupons", config, table)


class PageLinkResolveTest(unittest.TestCase):
    def test_list_page_coupon_gets_list_links_per_site(self):
        row = row_for({"title": "海外ツアー 韓国 5,000円引き", "category": "海外ツアー", "source_url": LIST_URL})
        self.assertEqual(row["掲載ページ"], "HISクーポン一覧")
        self.assertEqual(row["リンク設定"], "設定済み")
        self.assertEqual(row["ASP計測リンク（屋久島ファン）"], LIST_YF)
        self.assertEqual(row["ASP計測リンク（ウェルトリップ）"], LIST_WT)
        self.assertNotEqual(row["ASP計測リンク（屋久島ファン）"], row["ASP計測リンク（ウェルトリップ）"])
        # 分類「海外ツアー」・語「韓国」の決まりは使わない
        self.assertEqual(row["ASP計測リンク"], "")

    def test_line_page_coupon_gets_line_links(self):
        row = row_for({"title": "中四国発着 飛行機利用海外ツアークーポン", "source_url": LINE_URL})
        self.assertEqual(row["ASP計測リンク（屋久島ファン）"], LINE_YF)
        self.assertEqual(row["ASP計測リンク（ウェルトリップ）"], LINE_WT)
        self.assertEqual(row["掲載ページ"], "HIS中四国発 LINE新規会員限定クーポン")

    def test_unlisted_page_is_unset_and_never_falls_back(self):
        row = row_for({"title": "海外ツアー 韓国", "category": "海外ツアー", "source_url": "https://www.his-j.com/campaign/student/"})
        self.assertEqual(row["リンク設定"], "未設定（表に無いページ）")
        for column in ("ASP計測リンク（屋久島ファン）", "ASP計測リンク（ウェルトリップ）", "ASP計測リンク"):
            self.assertEqual(row[column], "")
        self.assertNotIn(CATEGORY_LINK, json.dumps(row, ensure_ascii=False))
        self.assertNotIn(KEYWORD_LINK, json.dumps(row, ensure_ascii=False))

    def test_no_table_is_unset_even_with_category_links(self):
        legacy = {key: value for key, value in CONFIG.items() if key != "page_links"}
        row = row_for({"title": "海外ツアー", "category": "海外ツアー", "source_url": LIST_URL}, config=legacy)
        self.assertEqual(row["リンク設定"], "未設定（ページ表なし）")
        self.assertEqual(row["ASP計測リンク"], "")

    def test_missing_site_link_is_named(self):
        config = {"page_links": [{"page_url": LIST_URL, "page_name": "一覧", "links": {"yakushimafan": LIST_YF}}]}
        row = row_for({"title": "x", "source_url": LIST_URL}, config=config)
        self.assertEqual(row["リンク設定"], "未設定（ウェルトリップのリンクなし）")
        self.assertEqual(row["ASP計測リンク（屋久島ファン）"], LIST_YF)

    def test_other_providers_keep_category_rules(self):
        provider = {"id": "jtb", "label": "JTB"}
        row = generate_dashboard.format_coupon_row({"title": "国内", "category": "x"}, provider, "coupons",
                                                   {"category_links": {"default": {"url": CATEGORY_LINK}}})
        self.assertEqual(row["ASP計測リンク"], CATEGORY_LINK)
        self.assertNotIn("リンク設定", row)

    def test_page_url_normalization(self):
        for url in (LINE_URL, LINE_URL + "?a=1", LINE_URL + "#x", LINE_URL.replace("www.his-j.com", "WWW.HIS-J.COM")):
            self.assertEqual(affiliate_links.normalize_page_url(url), affiliate_links.normalize_page_url(LINE_URL))
        self.assertEqual(affiliate_links.normalize_page_url(LIST_URL), "https://www.his-j.com/campaign/shisaku")

    def test_problems_report_does_not_print_links(self):
        config = {"page_links": [{"page_url": LIST_URL, "page_name": "", "links": {"yakushimafan": LIST_YF}},
                                 {"page_url": LIST_URL, "page_name": "dup", "links": {"yakushimafan": "http://x", "welltrip": LIST_WT}}]}
        problems = affiliate_links.page_link_problems(config)
        text = "\n".join(problems)
        self.assertIn("page_name がありません", text)
        self.assertIn("ウェルトリップのリンクがありません", text)
        self.assertIn("重なっています", text)
        self.assertIn("https で始まりません", text)
        self.assertNotIn("TEST-list", text)


class ConfigMergeTest(unittest.TestCase):
    def test_new_place_page_links_join_legacy_category_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config" / "affiliate_links").mkdir(parents=True)
            (root / "config" / "his_affiliate_links.json").write_text(json.dumps({"category_links": {"default": {"url": CATEGORY_LINK}}}))
            (root / "config" / "affiliate_links" / "his.json").write_text(json.dumps({"page_links": CONFIG["page_links"]}))
            with mock.patch.object(affiliate_links, "ROOT", root), mock.patch.object(affiliate_links, "LINKS_DIR", root / "config" / "affiliate_links"):
                merged = affiliate_links.load_affiliate_config("his")
                self.assertIn("category_links", merged)
                self.assertEqual(len(affiliate_links.page_link_table(merged)), 2)
                self.assertEqual(affiliate_links.affiliate_setup_status("his"), "掲載ページの表 2ページ")
                payload = affiliate_links.secret_payload()
                self.assertEqual(list(payload), ["his"])
                self.assertEqual(payload["his"]["page_links"], CONFIG["page_links"])


class ProviderPayloadTest(unittest.TestCase):
    def build(self, root, config):
        registry_provider = dict(HIS, coverage_status="auto_daily", site_targets=["ウェルトリップ", "屋久島ファン"])
        with mock.patch.object(generate_dashboard, "ROOT", root), \
                mock.patch.object(generate_dashboard, "PREVIOUS_DASHBOARD", root / "dashboard" / "latest.json"), \
                mock.patch.object(generate_dashboard, "load_affiliate_config", return_value=config), \
                mock.patch.object(generate_dashboard, "affiliate_setup_status", return_value="設定済み"):
            return generate_dashboard.build_provider_payload(registry_provider)

    def setup_data(self, root):
        data = root / "his_coupon_data"
        data.mkdir(parents=True)
        coupons = [
            {"id": "a", "title": "一覧の券", "category": "海外ツアー", "stock_status": "配布中", "source_url": LIST_URL},
            {"id": "b", "title": "別ページの券", "category": "海外ツアー", "stock_status": "配布中", "source_url": "https://www.his-j.com/campaign/other/"},
            {"id": "c", "title": "終わった別ページの券", "category": "海外ツアー", "stock_status": "配布終了", "source_url": "https://www.his-j.com/campaign/other/"},
        ]
        (data / "coupons_2026-11-28.json").write_text(json.dumps(coupons, ensure_ascii=False), encoding="utf-8")
        payload = his_extra_pages.collect(fetch=lambda url: (200, LINE_HTML))
        his_extra_pages.save(payload, data / "extra_pages_latest.json")

    def test_unset_count_and_extra_page_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.setup_data(root)
            payload = self.build(root, CONFIG)
            self.assertTrue(payload["page_link_mode"])
            self.assertEqual(payload["page_link_table_source"], "secrets")
            self.assertEqual(payload["page_link_unset_count"], 1)  # 別ページの配布中1件（配布終了は数えない）
            self.assertIn("リンク未設定 1件", payload["asp_setup_status"])
            self.assertEqual(payload["page_link_pages"][0]["status"], "未設定（表に無いページ）")
            extra = payload["extra_page_rows"]
            self.assertEqual(len(extra), 1)
            self.assertEqual(extra[0]["詳細URL"], LINE_URL)
            self.assertEqual(extra[0]["ASP計測リンク（屋久島ファン）"], LINE_YF)
            self.assertEqual(extra[0]["クーポンコード"], "CHU3TESTCODEAAA / CHU1TESTCODEBBB")
            self.assertEqual(len(payload["rows"]), 3)  # 一覧の券の件数に混ぜない

    def test_previous_dashboard_table_is_carried_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.setup_data(root)
            first = self.build(root, CONFIG)
            (root / "dashboard").mkdir()
            (root / "dashboard" / "latest.json").write_text(json.dumps({"providers": [first]}, ensure_ascii=False), encoding="utf-8")
            carried = self.build(root, {})
            self.assertEqual(carried["page_link_table_source"], "previous_dashboard")
            self.assertEqual(carried["rows"][0]["ASP計測リンク（屋久島ファン）"], LIST_YF)
            self.assertEqual(carried["extra_page_rows"][0]["ASP計測リンク（ウェルトリップ）"], LINE_WT)
            (root / "dashboard" / "latest.json").write_text(json.dumps({"providers": [carried]}, ensure_ascii=False), encoding="utf-8")
            again = self.build(root, {})
            self.assertEqual(again["page_link_table_source"], "none")
            self.assertEqual(again["rows"][0]["リンク設定"], "未設定（ページ表なし）")


class ExtraPagesTest(unittest.TestCase):
    def test_line_page_is_read_with_its_own_url(self):
        coupons = his_extra_pages.parse_landing_coupon_page(LINE_HTML, his_extra_pages.EXTRA_PAGES[0], "2026-11-28T21:00:00+09:00")
        self.assertEqual(len(coupons), 1)
        coupon = coupons[0]
        self.assertEqual(coupon["source_url"], LINE_URL)
        self.assertEqual(coupon["title"], "中四国発着 飛行機利用海外ツアークーポン")
        self.assertEqual([item["code"] for item in coupon["coupon_codes"]], ["CHU3TESTCODEAAA", "CHU1TESTCODEBBB"])
        self.assertNotIn("CHUSTORE3000", json.dumps(coupon))  # 注釈に隠れた店舗用コードは読まない
        self.assertEqual(coupon["coupon_codes"][0]["discount"], "3,000円引(1グループあたり)")
        self.assertEqual(coupon["booking_period"], "2025/04/01 10:00～2027/03/31 23:59")
        self.assertEqual(coupon["stock_status"], "配布中")
        self.assertEqual(coupon["target"], "LINE登録された方のみ割引適用されます。")

    def test_past_booking_end_is_ended(self):
        coupons = his_extra_pages.parse_landing_coupon_page(LINE_HTML, his_extra_pages.EXTRA_PAGES[0], "2027-04-02T09:00:00+09:00")
        self.assertEqual(coupons[0]["stock_status"], "配布終了")

    def test_failed_page_keeps_previous_coupons(self):
        first = his_extra_pages.collect(fetch=lambda url: (200, LINE_HTML))
        failed = his_extra_pages.collect(fetch=lambda url: (403, ""), previous=first)
        page = failed["pages"][0]
        self.assertFalse(page["ok"])
        self.assertIn("403", page["error"])
        self.assertEqual(page["coupons"], first["pages"][0]["coupons"])
        self.assertEqual(page["last_success_at"], first["pages"][0]["last_success_at"])
        broken = his_extra_pages.collect(fetch=lambda url: (200, "<html>形が違う</html>"), previous=first)
        self.assertFalse(broken["pages"][0]["ok"])
        self.assertEqual(len(broken["pages"][0]["coupons"]), 1)

    def test_monitor_run_survives_extra_page_failure(self):
        import his_coupon_monitor

        with mock.patch.object(his_extra_pages, "update", side_effect=RuntimeError("boom")):
            his_coupon_monitor.update_extra_pages()  # 例外を外へ出さない


if __name__ == "__main__":
    unittest.main()
