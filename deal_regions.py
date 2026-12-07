"""クーポン・お得情報・速報イベントから地域名・エリアを抽出する。"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

# 表示順を保つためのエリア定義（グループ, エリア名, キーワード一覧）
AREA_DEFINITIONS: list[tuple[str, str, tuple[str, ...]]] = [
    (
        "国内",
        "北海道",
        (
            "北海道", "札幌", "函館", "小樽", "旭川", "富良野", "美瑛", "帯広", "十勝",
            "釧路", "知床", "ニセコ", "登別", "洞爺湖", "定山渓", "トマム", "稚内",
            "網走", "紋別", "阿寒", "層雲峡", "北見", "千歳", "支笏湖", "道北", "道南",
            "道東", "道央", "サホロ", "ルスツ", "留寿都", "キロロ", "星野リゾート トマム",
        ),
    ),
    (
        "国内",
        "東北",
        (
            "東北", "青森", "岩手", "宮城", "秋田", "山形", "福島", "仙台", "盛岡",
            "弘前", "八戸", "松島", "蔵王", "秋保", "作並", "花巻", "安比", "十和田",
            "奥入瀬", "会津", "磐梯", "裏磐梯", "いわき", "郡山", "銀山温泉", "乳頭温泉",
            "鳴子温泉", "男鹿", "角館", "田沢湖", "平泉", "三陸", "気仙沼", "米沢",
            "天童", "あつみ温泉", "かみのやま温泉", "飯坂温泉", "土湯温泉", "岳温泉",
        ),
    ),
    (
        "国内",
        "関東",
        (
            "関東", "北関東", "南関東", "首都圏", "東京", "神奈川", "千葉", "埼玉",
            "茨城", "栃木", "群馬", "横浜", "みなとみらい", "鎌倉", "湘南", "江ノ島",
            "箱根", "小田原", "湯河原", "強羅", "仙石原", "芦ノ湖", "日光", "鬼怒川",
            "那須", "塩原", "宇都宮", "草津", "伊香保", "水上", "みなかみ", "四万温泉",
            "万座", "老神温泉", "舞浜", "浦安", "ディズニー", "幕張", "房総", "鴨川",
            "館山", "木更津", "成田", "銚子", "大洗", "水戸", "つくば", "筑波",
            "秩父", "川越", "長瀞", "新宿", "渋谷", "銀座", "浅草", "お台場", "品川",
            "池袋", "上野", "丸の内", "八丈島", "小笠原", "伊豆大島", "新島", "神津島",
        ),
    ),
    (
        "国内",
        "甲信越・北陸",
        (
            "甲信越", "北陸", "信州", "新潟", "にいがた", "富山", "石川", "福井", "山梨", "長野",
            "軽井沢", "かるいざわ", "白馬", "上高地", "松本", "諏訪", "蓼科", "八ヶ岳", "野沢温泉",
            "志賀高原", "湯田中", "渋温泉", "別所温泉", "昼神温泉", "阿智村", "戸隠",
            "河口湖", "富士五湖", "山中湖", "石和温泉", "清里", "昇仙峡", "下部温泉",
            "越後湯沢", "妙高", "赤倉", "佐渡", "月岡温泉", "瀬波温泉", "長岡",
            "金沢", "加賀", "山代温泉", "山中温泉", "片山津温泉", "和倉温泉", "能登",
            "輪島", "千里浜", "黒部", "宇奈月", "立山", "氷見", "あわら温泉", "芦原温泉",
            "越前", "敦賀", "若狭",
        ),
    ),
    (
        "国内",
        "東海",
        (
            "東海", "中部", "岐阜", "静岡", "愛知", "三重", "名古屋", "熱海", "伊豆",
            "下田", "伊東", "修善寺", "稲取", "熱川", "堂ヶ島", "土肥", "浜松", "浜名湖",
            "舘山寺", "御殿場", "富士宮", "焼津", "掛川", "高山", "飛騨", "白川郷",
            "下呂", "奥飛騨", "平湯", "郡上", "長良川", "伊勢", "志摩", "鳥羽", "賢島",
            "長島", "ナガシマ", "鈴鹿", "湯の山", "熊野", "蒲郡", "知多", "犬山", "豊橋",
        ),
    ),
    (
        "国内",
        "関西",
        (
            "関西", "近畿", "滋賀", "京都", "大阪", "兵庫", "奈良", "和歌山", "神戸",
            "有馬温泉", "城崎温泉", "淡路島", "姫路", "宝塚", "赤穂", "ネスタリゾート",
            "嵐山", "祇園", "四条河原町", "天橋立", "伊根", "宇治", "丹後", "夕日ヶ浦",
            "梅田", "難波", "なんば", "心斎橋", "天王寺", "USJ", "ユニバーサル",
            "白浜", "南紀", "那智勝浦", "勝浦温泉", "高野山", "串本", "龍神温泉",
            "琵琶湖", "大津", "おごと温泉", "雄琴温泉", "長浜", "彦根", "信楽",
        ),
    ),
    (
        "国内",
        "中国・四国",
        (
            "中国地方", "四国", "山陰", "山陽", "瀬戸内", "鳥取", "島根", "岡山",
            "広島", "山口", "徳島", "香川", "愛媛", "高知", "宮島", "尾道", "福山",
            "呉", "倉敷", "湯郷温泉", "湯原温泉", "出雲", "松江", "玉造温泉", "隠岐",
            "皆生温泉", "三朝温泉", "米子", "大山", "萩", "下関", "湯田温泉", "長門湯本",
            "角島", "道後温泉", "松山", "今治", "しまなみ", "高松", "琴平", "こんぴら",
            "小豆島", "直島", "丸亀", "鳴門", "祖谷", "大歩危", "四万十", "足摺", "桂浜",
        ),
    ),
    (
        "国内",
        "九州",
        (
            "九州", "福岡", "佐賀", "長崎", "熊本", "大分", "宮崎", "みやざき", "鹿児島", "博多",
            "天神", "糸島", "門司港", "北九州", "小倉", "原鶴温泉", "由布院", "湯布院",
            "別府", "日田", "九重", "黒川温泉", "阿蘇", "天草", "人吉", "山鹿",
            "ハウステンボス", "雲仙", "佐世保", "五島", "壱岐", "対馬", "島原", "平戸",
            "嬉野温泉", "武雄温泉", "唐津", "呼子", "指宿", "霧島", "桜島", "屋久島",
            "奄美", "あまみ", "与論", "ヨロン", "種子島", "高千穂", "青島", "シーガイア", "日南",
        ),
    ),
    (
        "国内",
        "沖縄",
        (
            "沖縄", "那覇", "恩納村", "恩納", "名護", "北谷", "読谷", "糸満", "本部",
            "美ら海", "宜野湾", "豊見城", "うるま", "石垣島", "石垣", "宮古島",
            "西表島", "竹富島", "小浜島", "久米島", "慶良間", "座間味", "伊良部島",
            "下地島", "八重山",
        ),
    ),
    (
        "海外",
        "ハワイ・グアム・サイパン",
        (
            "ハワイ", "ホノルル", "オアフ", "ワイキキ", "マウイ", "カウアイ", "コナ",
            "グアム", "サイパン",
        ),
    ),
    (
        "海外",
        "韓国",
        ("韓国", "ソウル", "釜山", "プサン", "済州", "チェジュ", "明洞", "仁川", "大邱"),
    ),
    (
        "海外",
        "台湾",
        ("台湾", "台北", "高雄", "台中", "台南", "九份", "桃園"),
    ),
    (
        "海外",
        "東南アジア・東アジア",
        (
            "アジア", "東南アジア", "タイ旅行", "タイツアー", "タイ行き", "バンコク", "プーケット", "チェンマイ", "パタヤ",
            "シンガポール", "ベトナム", "ダナン", "ホーチミン", "ハノイ", "フーコック",
            "バリ島", "インドネシア", "ジャカルタ", "マレーシア", "クアラルンプール",
            "ペナン", "コタキナバル", "セブ", "フィリピン", "マニラ", "カンボジア",
            "アンコールワット", "香港", "マカオ", "上海", "北京", "大連", "青島",
            "インド旅行", "インドツアー", "モルディブ", "スリランカ",
        ),
    ),
    (
        "海外",
        "ヨーロッパ",
        (
            "ヨーロッパ", "欧州", "フランス", "パリ", "ニース", "モンサンミッシェル",
            "イタリア", "ローマ", "ミラノ", "ベネチア", "ヴェネツィア", "フィレンツェ",
            "ナポリ", "スペイン", "バルセロナ", "マドリード", "イギリス", "ロンドン",
            "ドイツ", "フランクフルト", "ミュンヘン", "スイス", "チューリッヒ",
            "オーストリア", "ウィーン", "チェコ", "プラハ", "ハンガリー", "ブダペスト",
            "北欧", "フィンランド", "ヘルシンキ", "ノルウェー", "スウェーデン", "デンマーク",
            "アイスランド", "ギリシャ", "アテネ", "サントリーニ", "トルコ", "イスタンブール",
            "カッパドキア", "ポルトガル", "リスボン", "オランダ", "アムステルダム",
            "ベルギー", "クロアチア", "ドブロブニク", "ポーランド", "マルタ",
        ),
    ),
    (
        "海外",
        "アメリカ・カナダ",
        (
            "アメリカ", "米国", "ニューヨーク", "ロサンゼルス", "ラスベガス",
            "サンフランシスコ", "フロリダ", "オーランド", "アナハイム", "シアトル",
            "シカゴ", "ボストン", "ワシントン", "グランドキャニオン", "アラスカ",
            "カナダ", "バンクーバー", "トロント", "バンフ", "イエローナイフ", "ナイアガラ",
            "メキシコ", "カンクン", "中南米", "ペルー", "マチュピチュ",
        ),
    ),
    (
        "海外",
        "オセアニア",
        (
            "オセアニア", "オーストラリア", "シドニー", "ケアンズ", "ゴールドコースト",
            "メルボルン", "パース", "ブリスベン", "ウルル", "エアーズロック",
            "ニュージーランド", "オークランド", "クイーンズタウン", "タヒチ",
            "ニューカレドニア", "フィジー",
        ),
    ),
    (
        "海外",
        "中東・アフリカ",
        ("ドバイ", "アブダビ", "エジプト", "カイロ", "モロッコ", "ケニア", "南アフリカ", "カタール", "ドーハ"),
    ),
]

NATIONAL_PATTERNS = (
    "全国の対象施設",
    "全国共通",
    "全国対象",
    "全国で使",
    "全国の宿",
    "全国のホテル",
    "国内宿泊",
    "国内旅行",
    "国内ツアー",
    "国内添乗員",
    "国内ダイナミックパッケージ",
    "国内航空券",
    "国内ホテル",
    "(国内)",
    "（国内）",
)

OVERSEAS_GENERAL_PATTERNS = (
    "海外旅行",
    "海外ツアー",
    "海外添乗員",
    "海外航空券",
    "海外ホテル",
    "海外ダイナミックパッケージ",
    "海外宿泊",
    "海外レンタカー",
    "海外Wi-Fi",
    "海外アクティビティ",
    "海外タイムセール",
    "(海外)",
    "（海外）",
)

# 「〇〇発」「〇〇版」など出発地・配信版の表記をエリア判定から除外するためのパターン
_DEP_PLACE = (
    r"(?:北海道|東北|関東|北関東|南関東|首都圏|甲信越|北陸|中部|東海|関西|近畿|中国|四国|九州|沖縄|"
    r"羽田|成田|関空|伊丹|中部国際|新千歳|"
    r"東京|大阪|京都|兵庫|神奈川|千葉|埼玉|茨城|栃木|群馬|青森|岩手|宮城|秋田|山形|福島|"
    r"新潟|富山|石川|福井|山梨|長野|岐阜|静岡|愛知|三重|滋賀|奈良|和歌山|鳥取|島根|岡山|"
    r"広島|山口|徳島|香川|愛媛|高知|福岡|佐賀|長崎|熊本|大分|宮崎|鹿児島|札幌|仙台|名古屋|神戸)"
    r"(?:都|道|府|県|空港)?"
)
DEPARTURE_SUFFIX_RE = re.compile(
    rf"{_DEP_PLACE}(?:[・、/／&\s]+{_DEP_PLACE})*(?:発着|発|出発|版)"
)

AREA_CATALOG: list[dict[str, str]] = [
    {"group": "国内", "name": "全国・国内全般"},
    *({"group": group, "name": name} for group, name, _ in AREA_DEFINITIONS if group == "国内"),
    {"group": "海外", "name": "海外全般"},
    *({"group": group, "name": name} for group, name, _ in AREA_DEFINITIONS if group == "海外"),
]


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").strip()


def _strip_departure_phrases(text: str) -> str:
    """出発地・配信版表記（例: 東北・新潟発、首都圏版）を目的地判定から除く。"""
    return DEPARTURE_SUFFIX_RE.sub(" ", text)


KATAKANA_ONLY_RE = re.compile(r"^[ァ-ヶー・]+$")
ASCII_WORD_RE = re.compile(r"^[A-Za-z0-9]+$")


def _compile_term_pattern(term: str) -> re.Pattern[str]:
    escaped = re.escape(term)
    if KATAKANA_ONLY_RE.match(term) and len(term) <= 3:
        return re.compile(
            rf"(?<![ァ-ヶー]){escaped}(?=(?:ツアー|ホテル|リゾート|ビレッジ|エリア|フェス|パック|プラン|航空|旅行)|[^ァ-ヶー]|$)",
            re.IGNORECASE,
        )
    if ASCII_WORD_RE.match(term):
        return re.compile(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", re.IGNORECASE)
    return re.compile(escaped, re.IGNORECASE)


_COMPILED_AREA_DEFS: list[tuple[str, str, list[tuple[str, re.Pattern[str]]]]] = [
    (group, area_name, [(term, _compile_term_pattern(term)) for term in keywords])
    for group, area_name, keywords in AREA_DEFINITIONS
]


def _match_terms(text: str, patterns: list[tuple[str, re.Pattern[str]]]) -> list[str]:
    hits: list[str] = []
    if not text:
        return hits
    for term, pattern in patterns:
        if pattern.search(text):
            if term not in hits:
                hits.append(term)
    return hits


def extract_regions(
    *,
    booking_regions: str = "",
    title: str = "",
    category: str = "",
    conditions: str = "",
    display_area: str = "",
    evidence: str = "",
) -> dict[str, Any]:
    """クーポン情報からエリア一覧・一致した地名・表示用地域テキストを返す。"""
    booking_norm = _normalize(booking_regions)
    title_norm = _normalize(title)
    cat_norm = _normalize(category)
    cond_norm = _normalize(conditions)
    disp_norm = _normalize(display_area)
    evid_norm = _normalize(evidence)

    # 目的地・対象地域の判定用テキスト（出発地・配信版表記は誤爆防止のため除く）
    primary_parts = [booking_norm, title_norm, cat_norm]
    primary_text = " ".join(p for p in primary_parts if p)
    primary_clean = _strip_departure_phrases(primary_text)
    secondary_text = " ".join(p for p in [cond_norm, evid_norm] if p)
    secondary_clean = _strip_departure_phrases(secondary_text)

    areas: list[str] = []
    matched_terms: list[str] = []

    def scan(text: str) -> None:
        for _group, area_name, patterns in _COMPILED_AREA_DEFS:
            hits = _match_terms(text, patterns)
            if hits:
                if area_name not in areas:
                    areas.append(area_name)
                for h in hits:
                    if h not in matched_terms:
                        matched_terms.append(h)

    # 予約対象地域・タイトル・カテゴリを優先スキャン
    scan(primary_clean)
    # まだ具体エリアが取れていなければ条件・根拠からもスキャン
    if not areas and secondary_clean:
        scan(secondary_clean)

    # 検索語としては出発地や条件内の地名も拾っておく（フリーワード検索用）
    full_text = " ".join(p for p in [booking_norm, disp_norm, title_norm, cat_norm, cond_norm, evid_norm] if p)
    if full_text:
        for _group, _area_name, patterns in _COMPILED_AREA_DEFS:
            for h in _match_terms(full_text, patterns):
                if h not in matched_terms:
                    matched_terms.append(h)

    # 全国・国内全般 / 海外全般 の判定
    has_domestic_specific = any(
        a in areas for g, a, _ in AREA_DEFINITIONS if g == "国内"
    )
    has_overseas_specific = any(
        a in areas for g, a, _ in AREA_DEFINITIONS if g == "海外"
    )

    combined_for_scope = " ".join(p for p in [booking_norm, title_norm, cat_norm, cond_norm] if p)
    if not has_overseas_specific and any(p in combined_for_scope for p in OVERSEAS_GENERAL_PATTERNS):
        if "海外全般" not in areas:
            areas.append("海外全般")
    if not has_domestic_specific and any(p in combined_for_scope for p in NATIONAL_PATTERNS):
        if "全国・国内全般" not in areas:
            areas.append("全国・国内全般")
    elif not areas and disp_norm == "全国共通":
        areas.append("全国・国内全般")

    # 表示用の短い地域文字列
    region_label = ""
    if booking_norm:
        region_label = booking_norm
    elif areas:
        region_label = "・".join(areas[:4]) + (" ほか" if len(areas) > 4 else "")
    elif disp_norm:
        region_label = disp_norm

    return {
        "areas": areas,
        "region_terms": matched_terms[:20],
        "region": region_label,
    }
