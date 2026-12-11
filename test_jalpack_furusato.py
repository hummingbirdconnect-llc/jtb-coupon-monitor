import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import jalpack_coupon_monitor as m

PAGE = m.FURUSATO_BASE + "thu.html"


def card(title, body, href):
    link = f'<a href="{href}">詳細はこちら</a>' if href else ""
    return f"<div><div><h5>{title}</h5></div><p>{body}</p><div>{link}</div></div>"


HTML = "<div>" + card(
    "JALふるさと応援割　十勝を満喫しよう！",
    "JALダイナミックパッケージ 5,000円助成（1名様） 対象期間： 2026年12月1日～2027年3月27日 利用条件： ●帯広市内に1泊以上",
    "/jp/ja/domtour/furusato/obihiro/",
) + card(
    "JALふるさと応援割　高松から札幌へ", "限定オプショナルプランを500円にて購入可能（1名様1回） 対象期間：2026年11月19日～", "a/"
) + card("お得なキャンペーン情報", "抽選で当たる", "b/") + "</div>"


class FurusatoTests(unittest.TestCase):
    def test_one_row_per_card(self):
        found = m.parse_furusato_page("東北・北陸・関東", PAGE, HTML, "chrome")
        self.assertEqual(len(found), 2)
        first = found[0]
        self.assertEqual(first["discount"], "5,000円助成（1名様）")
        self.assertEqual(first["travel_period"], "2026年12月1日～2027年3月27日")
        self.assertEqual(first["detail_url"], "https://www.jal.co.jp/jp/ja/domtour/furusato/obihiro/")
        self.assertEqual(first["category"], "ふるさと応援")
        self.assertEqual(first["source_page"], PAGE)
        self.assertNotEqual(first["id"], found[1]["id"])
        self.assertIn("500円", found[1]["discount"])

    def test_card_without_link_does_not_borrow_neighbor(self):
        html = "<div>" + card("JALふるさと応援割　A", "1,000円助成", "") + card("JALふるさと応援割　B", "2,000円助成", "b/") + "</div>"
        self.assertEqual([c["title"][-1] for c in m.parse_furusato_page("x", PAGE, html, "chrome")], ["B"])

    def test_failed_page_keeps_previous_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "coupons_2026-12-11.json").write_text(
                json.dumps([{"id": "jalpack-furusato-x", "source_page": PAGE}, {"id": "other"}]), encoding="utf-8")
            with mock.patch.object(m, "DATA_DIR", Path(tmp)):
                self.assertEqual([c["id"] for c in m.previous_furusato(PAGE)], ["jalpack-furusato-x"])


if __name__ == "__main__":
    unittest.main()
