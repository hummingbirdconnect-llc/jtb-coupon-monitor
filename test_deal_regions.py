import unittest

from deal_regions import extract_regions


class TestDealRegions(unittest.TestCase):
    def test_booking_regions_extracts_multiple_domestic_areas(self):
        res = extract_regions(
            booking_regions="北海道・大阪府・沖縄県の対象施設",
            title="ホテル割引クーポン",
        )
        self.assertEqual(res["areas"], ["北海道", "関西", "沖縄"])
        self.assertEqual(res["region"], "北海道・大阪府・沖縄県の対象施設")
        self.assertIn("大阪", res["region_terms"])
        self.assertIn("沖縄", res["region_terms"])

    def test_departure_suffix_does_not_misclassify_overseas_deal(self):
        res = extract_regions(
            title="【オンライン予約限定】東北・新潟発 海外航空券+ホテル 最大15,000円引き",
            category="海外航空券+ホテル",
            display_area="東北版、甲信越（新潟）版",
        )
        self.assertEqual(res["areas"], ["海外全般"])
        # 出発地キーワードはフリーワード検索用には保持される
        self.assertIn("東北", res["region_terms"])
        self.assertIn("新潟", res["region_terms"])

    def test_katakana_boundary_prevents_false_positives(self):
        res = extract_regions(
            title="期間限定タイムセール バリューパック割引クーポン",
            category="国内宿泊",
        )
        self.assertNotIn("東南アジア・東アジア", res["areas"])
        self.assertEqual(res["areas"], ["全国・国内全般"])

    def test_overseas_destination_detected(self):
        res = extract_regions(
            title="オンライン配信限定！ウルルツアーお1人様最大20,000円引き",
            category="オーストラリアツアー",
        )
        self.assertEqual(res["areas"], ["オセアニア"])
        self.assertIn("オーストラリア", res["region_terms"])
        self.assertIn("ウルル", res["region_terms"])

    def test_onsen_and_hiragana_destination_detected(self):
        res = extract_regions(title="ひなタビみやざき宿泊キャンペーン 第2期")
        self.assertEqual(res["areas"], ["九州"])
        res2 = extract_regions(title="ホテルグランバッハ熱海クレッシェンド 2,000円OFFクーポン")
        self.assertEqual(res2["areas"], ["東海"])
        self.assertIn("熱海", res2["region_terms"])


if __name__ == "__main__":
    unittest.main()
