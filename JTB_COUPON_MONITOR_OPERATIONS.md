# OTAクーポン自動監視 - 運用マニュアル

> **リポジトリ**: https://github.com/hummingbirdconnect-llc/jtb-coupon-monitor
>
> **最終更新**: 2026年10月21日

---

## 2026-10 速報タブ・キャンペーン欄・JTB残り枚数

### ダッシュボードの入口

- 最初に開くのは「速報」タブです。選んだ日に新しく出たクーポンと消えたクーポンが、会社別に並びます
- 新しく出たものの印は「初登場」と「前にもあったものが再登場」の2種類。消えたものが後で戻った場合は「その後に再登場」です
- 30日で3回以上出入りしたクーポン（夜だけ出るHISのクーポンなど）には「30日で出入り N 回」の印
- 一覧に残ったまま枚数が尽きたもの・補充されたもの（配布終了・再開）の置き場所は、下の「在庫の出入り」です
- 上部の印は、定期で取得する12社の情報がいつ時点かを示すもの。じゃらん・楽天のように読み取りが止まっている会社は黄色になります
- 「キャンペーン・セール」タブの中身は、クーポン以外のセール・キャンペーン・ポイント・会員特典です。公式取得分には「公式で確認済み」、Grokの候補には「未確認」の印が付きます。期間がすべて過ぎたものは除外し、14日より古い情報には印を付けています
- 会社タブに並ぶのは定期で取得する12社だけで、残りは「その他の会社」から選ぶ形です。表を作るのは開いたタブの分だけ（全タブの表を最初に作ると、読み込みエラーが出ていました）

### JTB国内の配布状況

- 詳細ページの「終了いたしました」表示は、外部スクリプトが後から描くものです。そのため待ち時間しだいで判定が揺れ、同じクーポンが毎日「終了」「再開」を繰り返していました（9/15〜10/15で国内286回）
- 今の判定は、詳細ページで取れたパスワードごとに在庫API（`/myjtb/campaign/coupon/api/password-stock?password=...`）を呼ぶ方式です。詳細ページ自身もこのAPIを使っています。残り枚数のある額面が1つでもあれば配布中。全額面が品切れのとき、または予約受付の終了時刻を過ぎたときは配布終了です
- 残り枚数の表示先は、クーポン表の「残り枚数」列（「残り / 配布数」の形）。APIで取れなかったクーポンには、従来の判定が残ります
- JTBは上限に達すると配布を終え、予告なく追加配布することもあるため、補充による「再開」は在庫の出入りとして記録を残します

### 会社ごとの「変化とみなす条件」（2026-10-20 追加）

- 判断のもとは公式ページの日次データ（`coupons_YYYY-MM-DD.json`）です。差分記録より公式データを優先します
- JTBは、公式ページに載り続けている間の配布終了・再開を「新しく出たクーポン」「消えたクーポン」に数えません。速報タブの「在庫の出入り」と会社タブの変化ログにだけ残します
- 本物の新しいクーポン＝直近7日の公式データに一度も出ていないID。本物の消失＝公式ページから消えたまま戻っていないID
- 条件は `config/provider_registry.json` の会社ごとの `change_rules` で切り替えます。省略した会社は今までどおりの数え方です

| 設定 | 意味 | 既定 | JTB |
| --- | --- | --- | --- |
| `count_status_toggle_as_change` | 配布終了・再開をその日の主な変化に数える | `true` | `false` |
| `new_requires_unseen_days` | 新規と認めるために公式データに出ていないことを求める日数 | `0`（求めない） | `7` |
| `gone_requires_unlisted` | 消失と認めるために公式ページから消えていることを求める | `false` | `true` |

## 2026-07 OTA監視拡張

### 実行頻度（2026-10-20 改訂）

- GitHub Actionsの定期実行（cron）は廃止しました。`coupon-monitor.yml` は手動実行（`workflow_dispatch`）だけです
- 平日 7:00 / 15:45 JST: チーフbotがGitHub Actionsを手動実行し、**定期で取得する8社**（JTB、近畿日本ツーリスト、JALパック、じゃらん、楽天トラベル、るるぶトラベル、東武トップツアーズ、アソビュー）をまとめて取得します。会社を選ばず `provider_id: all` のまま実行し、範囲は `run_scope: due`
- 平日 7:00 / 15:45 JST: **HIS**は日本のMac miniのself-hostedランナー（`macmini-his`）で `his-monitor.yml` が自動実行します。海外IPのGitHub Actionsでは403になるため取得をここへ移しました。詳細は[HIS公式監視のself-hostedランナー](docs/his-self-hosted-runner.md)
- 毎日 6:45 / 15:30 JST: 日本のMac（launchd `com.hbconnect.provider-fetch-jp`）が**Booking.com・一休・Yahoo!トラベル**を取得します。この3社は海外IPのGitHub Actionsからは拒否される（Yahoo!トラベルは一休と同じ仕組みのため同じ扱い）ので、Actionsのまとめ実行からは外しています（`fetch_location: jp_mac`）
- 一休と Yahoo!トラベルは 2026-10-21 から専用の monitor（`ikkyu_coupon_monitor.py`・`yahoo_travel_coupon_monitor.py`、保存先 `ikkyu_coupon_data/`・`yahoo_travel_coupon_data/`）で公式のクーポン一覧を読みます。同じ管理IDのクーポンが両方に載るため、一休を先に取得し、相手にも載るものは `detail_data.shared_with` に記します（登録表で `ikkyu` を `yahoo_travel` より前に置く）。日本のMacの `provider-fetch-jp/run.sh` は、この2社の保存先も commit の対象に足し、対象に `yahoo_travel` を加える必要があります（2026-10-21 時点では未対応）
- それ以外の32社: 定期実行しない。**指定したときだけ**深掘りする（次項）
- 正本: `config/provider_registry.json` の `schedule`（`daily_provider_ids` が定期の9社、`jp_daily_provider_ids` が日本Macの3社。どちらにも載っていない会社は `on_demand`）。うちHISは `coupon-monitor.yml` の実行から `--exclude-provider-id his` で外し、`his-monitor.yml` が取得します

### 指定時の深掘り（定期で取得する会社以外）

深掘りとは、会社ごとに登録した公式のクーポン／キャンペーンページを取得し、前回から内容が変わっていればCodex監査候補（`codex_audit_queue/<会社ID>/`）を作ることです。クーポンだけでなくセール・ポイント・会員特典もキャンペーン種別として拾います。

- ダッシュボードの「指定時に深掘りする会社」から「GitHubで深掘り」を押す（`workflow_dispatch` で会社を選び、`deep_dive` を入れたまま実行）
- 手元で実行する場合:

```bash
python provider_check_runner.py --provider-id relux --deep && python generate_dashboard.py
```

- `--provider-id` を直指定すれば `--deep` は省略できます。`--scope all` で全社をまとめて回すときだけ `--deep` が必要です（付けないと旧URLの生存確認だけ）
- 各社の `official_domains`（公式ドメイン）が空だとCodex監査の結果が全件はじかれるため、必ず登録する
- 深掘り対象として公式ページを登録済みの会社: Relux、アクティビティジャパン、クラブツーリズム、JR東海ツアーズ、スカイパックツアーズ、読売旅行、トクー（`coverage_status: official_on_demand`）。ゆこゆこは既存の自動取得をそのまま指定時に動かします（`auto_on_demand`）。アソビュー・東武トップツアーズ・るるぶトラベル・Booking.comは2026-10-20に定期取得へ戻しました
- 深掘り結果は、Codex監査（`codex_audit_runner.py apply`）を通すと `official_coupon_data/<会社ID>/` に入り、ダッシュボードへ反映されます。監査前は記事由来の旧データを「深掘り前の旧データ」として表示します
- 公式ページの登録を増やす・変える: `config/provider_registry.json` の該当会社の `official_sources`（URL・取得方法・目的）を編集する

### 外部情報の候補（Grok検索）

ダッシュボードの「未確認の候補（外部情報）」欄は、Grokがweb検索（Xの投稿・公式サイト・ニュース）で見つけたクーポン・セール・キャンペーンの**未確認情報**です。公式ページの根拠がないため、Codex監査にも記事にも自動では流しません。

- 頻度: 定期で取得する12社は毎朝、指定時の会社（公式ページ登録済み）は月曜だけ。国内MacのCodex自動化「クーポン候補集め（Grok）毎朝」（07:15、`~/.codex/automations/coupon-discovery-daily/`）が `vault_box/tools/coupon-discovery-daily.sh` を実行し、`discovery_hints/` とダッシュボードをGitHubへ送ります。GitHub Actionsでは実行しません（Grokの個人契約が必要）
- 手元で試す: `python3 grok_deal_discovery.py --provider-id relux`（`--dry-run` で指示文だけ表示）。1社あたり4分前後かかる（web検索と閲覧を最大40往復）。12社で49分、月曜は25社で100分ほど
- 状態の意味: 「新規」は登録済み公式ページにも既知の題名にも一致しないもの。「既知（URL一致）」「既知（題名一致）」はすでに把握済み
- 候補を監視に加える手順: 候補の公式URLを開いて内容を確かめる → 「雛形をコピー」で得たJSONを `config/provider_registry.json` の該当会社の `official_sources` へ足す → `python3 provider_check_runner.py --provider-id <会社ID> --deep` で取得できることを確かめる → commit・push
- Grokの認証が切れると全社「失敗」になります。ターミナルで `~/.grok/bin/grok login` を実行して再ログインしてください
- 実行結果はCodexアプリの自動化の履歴に残る。Codexを使わない場合は `vault_box/tools/launchd/com.hbconnect.coupon-discovery-daily.plist` を代わりに登録する（両方は登録しない）

### 公式サイト内の自動発見

会社の入口ページ（`source_role: discovery_hub`）を登録すると、配下のキャンペーン・特集ページを許可パターン（`discovery_path_patterns`）に合うものだけ自動で見つけ、深掘りの対象に加えます。じゃらんに加え、Relux・アクティビティジャパン・クラブツーリズム・JR東海ツアーズ・トクーで有効です。見つかったページは `official_source_data/<会社ID>/state.json` の `discovered_urls` で確認できます。余計なページを拾うときは許可パターンを絞ります。

### ASP計測リンク（アフィリエイト用）

- 会社別の設定は `config/affiliate_links/<会社ID>.json`（形は `_template.json`）。`category_links.default.url` に貼れば、その会社の全クーポンに効きます
- ダッシュボードの各クーポン行に「ASP計測リンク」列、全社一覧に「ASP設定」列（設定済み／枠のみ／なし）が出ます。ASP計測リンクは**すでにアフィリエイト化済み**のリンクです。記事にはそのまま貼り、詳細URL（公式ページ）を別途アフィリエイト化しません。HISは詳細URLをASPリンクの飛ばし先に設定して運用しています
- URL入りのファイルはGitへ入れません。GitHub Actions では Secrets `AFFILIATE_LINKS_CONFIG`（`{"relux": {...}, "booking": {...}}` の形）から復元します
- HIS／JTB／KNT は従来の `config/<id>_affiliate_links.json` と Secrets のまま
- ダッシュボード上部の「資料」リンクから、このマニュアル・アフィリエイト設定の書き方・Codex監査の手順・会社一覧の設定を開けます

### HISの公式画面確認

HISはHTML内に残っていても、地域・時間帯・切替状態によって画面上では非表示のカードがあります。そのため、単純なHTML全件取得は使いません。

- 「海外旅行」「国内旅行」タブを順に開く
- 画面上で表示中のカードだけを対象にする
- 各タブ内の「詳細を見る」アコーディオンをすべて先に開く
- 海外・国内のタブごとに1回だけ画面撮影する（通常は合計2回）
- 撮影画像を画面上のカード座標で切り抜き、クーポン別の証拠画像として保存する
- 表示件数とHTML内の非表示件数を分けてダッシュボードへ表示する
- 画像は最新の表示カード分だけを保持し、過去画像を無制限に増やさない

生成先:

- `his_coupon_data/visual_observation_latest.json`: 表示地域、タブ別件数、確認時刻
- `dashboard/evidence/his/<coupon_id>.png`: カードごとの最新証拠画像

### ダッシュボード出力

`python3 generate_dashboard.py` は、同じ監視データから次の2ファイルを同時生成します。

- `dashboard/index.html`: 人が確認するダッシュボード
- `dashboard/latest.json`: クーポン更新処理が読む機械向けデータ

JSONには `schema_version` と会社別の `freshness_sla_hours` を含めます。更新処理は保存済みの鮮度表示を信用せず、`official_fetched_at` から現在時刻までの経過時間をこの許容時間と照合します。

ダッシュボードの鮮度は、ふだんは確定データの日付から計ります。公式ページ監視の会社で、最新の取得が「変更なし」（ページが監査で反映済みの内容のまま）かつ監査待ちが0件のときは、取得日から計ります。表示は「10/15 の内容・10/17 04:37 に変化なしを確認」のように、内容の日付と確かめた日時を並べます。取得が止まれば、許容時間を過ぎて期限超過へ戻ります。

片方の生成またはJSON契約の検証に失敗した場合は処理をエラー終了し、GitHub Actionsは生成物をコミットしません。クーポン更新処理は `latest.json` を先に確認し、取得失敗や鮮度不良の場合は公式ページ巡回へ自動で切り替えず停止します。

### 公式取得とCodex監査

GitHub Actionsは公式API・埋め込みJSON・HTML・Playwrightの順で取得し、ページ内容のhashが変わった場合に `codex_audit_queue/` へ監査候補JSONを保存します。OpenAI APIは実行しません。HISは公式画面の確認に成功した場合、検証済みフィードをGitHubへ保存します。WordPressへの同期は、国外IP制限を避けるため国内Macの定期処理が行います。記事本文、下書き、公開状態は変更しません。

Codex定期実行は監査候補を読み、`ota-official-deal-researcher` の基準で「掲載可・条件付き・掲載不可・終了済み」を分類します。公式URL、ページ内の根拠文、金額、コード、日付は `deal_audit_schema.py` でも再検証し、推測値、根拠文にない値、公式ドメイン外URLは採用しません。

公式ページ監査の初期対象は、じゃらん宿泊、Klook、楽天トラベル、Trip.comです。これは機能上の上限ではなく、公式取得元が設定済みの会社です。43社の取得スケジュールは維持し、公式取得元を追加できた会社からCodex監査対象へ昇格します。初回監査は比較用の基準データを作るだけで、WordPress下書きは作りません。

### 必須GitHub Secrets

| Secret | 用途 |
|--------|------|
| `GMAIL_ADDRESS` / `GMAIL_APP_PASSWORD` / `NOTIFY_EMAIL` | GitHub Actionsの差分通知 |

WordPress認証情報はGitHub Actionsでは使いません。国内Macの `vault_box/tools/.env` だけから読み、Gitへ保存しません。

### HIS一覧のWordPress自動同期

- GitHub ActionsはHIS公式画面の取得、件数・時刻・コード照合、フィード保存までを担当
- 国内Macは `vault_box/tools/sync-his-wordpress-feed-local.sh` で最新フィードを取得して送信
- `com.hbconnect.his-wordpress-sync` が各GitHub実行後に2回確認し、同じ確認時刻は再送しない
- 国内Macの `tools/.env` に `YF_WP_URL`、`YF_WP_USER`、`YF_WP_APP_PASSWORD` が必要
- 公式表示が10件未満、直前から40％超の急減、コード・期間の不一致、3時間超の古い結果は送信しない
- WordPressへ保存後、同じ件数・確認時刻・識別子・クーポンコードを読戻して確認
- 途中で失敗した場合、WordPressは直前の正常な一覧を保持
- WordPressの記事本文、下書き、公開状態、リンク設定は変更しない
- ログは `/Users/takamacmini/logs/his-wordpress-sync/` に保存

### 1社の異常で全体を止めない仕組み

- 会社別チェックは1社ずつ記録し、失敗した会社があっても残りの会社の保存・ダッシュボード更新・コミットまで進みます
- 失敗した会社は `provider_check_data/run-latest.json` の `error_provider_ids` と実行サマリーに出ます
- 全社が失敗したときだけ、後続の生成に意味がないので終了コード1で止まります
- 昔のように1社の失敗で止めたいときは `python3 provider_check_runner.py --scope all --deep --fail-on-error`
- 取得件数が前回より半分以上減った会社は「要確認」にし、今回分は `needs_review_coupons_<日付>.json` へ退避します。前回のデータはそのまま残り、「消失」としては記録しません
- 消失・新規の判定は前回取得した一覧（`coupons_<日付>.json`）を基準にします。累積台帳（`master_ids.json`）は初回確認日の記録用です
- 要確認を確認して「本当に減っただけ」と分かったときは `--init` で再取得すると、今回分を新しい基準として採用できます

### WordPress安全条件

- Codex監査が `high_confidence=true` かつ意味のある差分と判定した場合だけ処理
- 自動下書きはJSTで1日最大5件。6件目以降は保留キューへ送り、ユーザー確認を求める
- 公開記事は変更せず、`<slug>-coupon-update` の `draft` を作成または更新
- title/H1、H2/H3、本文、FAQ、CTA、slug、canonical、affiliate URLは保持
- 終了情報や前回データが公式ページから消えただけでは削除せず「要確認」で保持
- 自動生成後に人が下書きを編集した場合はhash不一致で停止
- 自動公開処理はない

状態確認:

```bash
python3 provider_check_runner.py --scope due
python3 generate_dashboard.py
python3 codex_audit_runner.py pending --json
python3 codex_audit_runner.py apply-all --dry-run
python3 wp_review_orchestrator.py --dry-run
```

6件目以降を同日に追加する場合だけ、ユーザー承認後の手動実行で `--approved-extra-drafts N` を指定します。認証設定や人手下書きの確認後に保留候補を再試行する場合は `--retry-attention` を使います。定期実行ではどちらも指定しません。

---

## 1. システム全体像

```
┌─ GitHub Actions（平日 7:00 / 15:45 JST 手動実行）───────┐
│                                                           │
│  ① JTBクーポンページをスクレイピング                      │
│     ├─ 国内クーポン一覧（CSSセレクタ方式）               │
│     ├─ 海外クーポン一覧（CSSセレクタ方式）               │
│     └─ Stock API で配布状況を判定                         │
│                                                           │
│  ② KNTクーポンページをスクレイピング                      │
│     ├─ 獲得クーポン一覧                                  │
│     └─ クーポンコード一覧                                │
│                                                           │
│  ③ 前日との差分を検出                                    │
│     ├─ 🆕 新規: 今日初めて出現したクーポン               │
│     ├─ ❌ 消失: 昨日まであったが今日消えた               │
│     ├─ 🔴 配布終了: Stock API で終了判定（JTBのみ）      │
│     └─ 🟢 配布再開: 終了→再開（JTBのみ）                │
│                                                           │
│  ④ 結果を保存                                            │
│     ├─ GitHub: master_ids.json + 日次JSON + レポート     │
│     ├─ Google Sheets: 4つのシート                        │
│     └─ メール: 変動があれば差分レポートを送信            │
└───────────────────────────────────────────────────────────┘

監視対象URL:
  JTB国内: https://www.jtb.co.jp/myjtb/campaign/coupon/
  JTB海外: https://www.jtb.co.jp/myjtb/campaign/kaigaicoupon/
  KNT獲得: https://www.knt.co.jp/coupon/get/
  KNTコード: https://www.knt.co.jp/coupon/code/
```

### 生成されるファイル

| 場所 | ファイル | 内容 |
|------|---------|------|
| GitHub | `jtb_coupon_data/master_ids.json` | JTBクーポンID台帳（差分検出用） |
| GitHub | `jtb_coupon_data/coupons_YYYY-MM-DD.json` | JTB日次スクレイピングデータ |
| GitHub | `jtb_coupon_data/change_log.json` | JTB変動ログ（90日ローリング） |
| GitHub | `jtb_coupon_data/report_YYYY-MM-DD.md` | JTB日次レポート |
| GitHub | `knt_coupon_data/master_ids.json` | KNTクーポンID台帳 |
| GitHub | `knt_coupon_data/coupons_YYYY-MM-DD.json` | KNT日次スクレイピングデータ |
| GitHub | `knt_coupon_data/change_log.json` | KNT変動ログ（90日ローリング） |
| GitHub | `knt_coupon_data/report_YYYY-MM-DD.md` | KNT日次レポート |
| Google Sheets | 「JTB_現在のクーポン」 | JTB全クーポン一覧（配布状況色分け） |
| Google Sheets | 「JTB_変動ログ」 | JTB日々の変化記録 |
| Google Sheets | 「KNT_現在のクーポン」 | KNT全クーポン一覧 |
| Google Sheets | 「KNT_変動ログ」 | KNT日々の変化記録 |

※ 日次ファイル（coupons_*.json, report_*.md）は30日経過で自動削除されます。

---

## 2. 毎日の運用

### 通常時: 何もしなくてOK

平日の7:00と15:45に、チーフbotがGitHub Actionsの全体チェックを手動実行します。Booking.com・一休・Yahoo!トラベルは日本のMacが6:45と15:30に取得します。全体チェックで変動があればメール通知されます。

### 結果の確認（Google Sheets）

**「JTB_現在のクーポン」シートを開くだけで、今取得可能なクーポンが全部わかります。**

- 🟢 配布中のクーポンが上に、🔴 配布終了が下に表示
- 配布終了行は薄赤で色付け
- 割引額・クーポンコード・パスワード・期間を一覧表示

### 毎朝のX投稿（サイト別デイリーツリー）

毎朝の自動実行で `tweets_output/x_threads_YYYY-MM-DD.md` が生成されます。
屋久島ファン / ウェルトリップ / トリップブッキングの3サイト×重要度トップ3クーポン×各3投稿のツリーです。

**毎朝の投稿と実績記録は「X投稿管理」スプレッドシートが主入口**（毎朝7時過ぎに自動同期）:

1. 「X投稿管理」スプレッドシートの「投稿キュー」タブを開く（一番上が今日の分・磨き版優先）
2. 本文セルをコピーして投稿 → 同ツリーの2投稿目・3投稿目を自分の投稿へのリプライとして続ける
3. リンクは3投稿目のみ（1投稿目にリンクを入れるとXのアルゴリズムでインプレッションが下がるため）
4. 投稿から2〜3日後、「実績入力」タブのインプレッション列に数字を入れる → 翌朝自動でパターン淘汰エンジンに反映され、「パターン成績」タブが更新される

セットアップ（初回1回だけ）: https://sheets.new で「X投稿管理」を作成 →
`claude-seo-analyst@claude-seo-analyst.iam.gserviceaccount.com` を編集者で共有 →
`config/x_thread_sheets.json` の `spreadsheet_id` にIDを記入。
Macが起動していなかった日はスプシ同期が走らないため、GitHubのファイルを直接開いてもよい:
`https://github.com/hummingbirdconnect-llc/jtb-coupon-monitor/blob/main/tweets_output/x_threads_YYYY-MM-DD.md`

### 投稿パターンのローテーションと実績淘汰

投稿の単調化を防ぐため、1投稿目のフックは複数パターン（数字直球・問いかけ・損失回避・期限カウントダウン・復活速報・新着速報・定点確認など）を日替わりでローテーションします。

- パターン定義: `config/x_thread_patterns.json`（自由に追加・編集可。`status: "retired"` で引退）
- 選択ルール: 同じ日の3ツリーは必ず別パターン／前日使ったパターンは出にくい／新規・再開・期限間近のクーポンには専用パターンを優先
- 使用履歴: `tweets_output/x_pattern_usage.json`（自動記録）

**反応の良いパターンを残す**には、投稿から2〜3日後にXアナリティクスの数字を記録します:

```bash
# 例: 7/10の屋久島ファン ツリー1がインプレ3,500だった
python record_x_perf.py add --date 2026-07-10 --site yf --tree 1 --imp 3500 --likes 8

# パターン別の成績と引退候補を見る
python record_x_perf.py report
```

- 記録が溜まると、成績の良いパターンが自動的に出やすくなります（選択率0.5〜2.0倍）
- 記録3件以上で平均スコア0.6未満のパターンは「引退候補」としてレポートに出ます（自動では引退しません）
- Claudeに「7/10の屋久島ツリー1はインプレ3500だった」と伝えて記録してもらうこともできます

調整したいとき:
- 記事リンク先・対象OTAの追加削除: `config/x_thread_sites.json` の `article_map`
- クーポンコードを投稿に表示してよいOTA: 同ファイルの `trusted_code_providers`（データ取得時にコードが完全形と確認できたOTAだけ追加。JTB/HISは切り詰めを確認済みのため非表示）
- 投稿パターンの追加・引退: `config/x_thread_patterns.json`
- トーン・スコアリング: `generate_x_threads.py` の `TONES` / `score_coupon()`
- 手動再生成: `python generate_x_threads.py --source remote`

---

## 3. よく使う操作

### 3-1. 手動で今すぐ実行

1. https://github.com/hummingbirdconnect-llc/jtb-coupon-monitor/actions
2. 「Coupon Monitor (JTB + KNT)」→「Run workflow」→「Run workflow」

### 3-2. ターミナルで確認

```bash
cd ~/jtb-coupon-monitor

# 手動でフル実行
python3 jtb_coupon_monitor.py
python3 knt_coupon_monitor.py

# 初回セットアップ（マスター台帳をリセットしたい場合）
python3 jtb_coupon_monitor.py --init
python3 knt_coupon_monitor.py --init
```

### 3-3. 実行時間の変更

GitHub Actionsの定期実行は2026-10-20に廃止しました。`coupon-monitor.yml` には `schedule`（cron）がなく、実行する時刻はチーフbotの手動実行で決めます（平日 7:00 / 15:45 JST）。
HISだけは `his-monitor.yml`（self-hostedランナー）に `schedule` があり、平日 7:00 / 15:45 JST に自動実行します。

定期実行へ戻す場合は `.github/workflows/coupon-monitor.yml` の `on:` に `schedule` を足します。

```yaml
on:
  schedule:
    # 朝7時（JST）→ UTC 22:00
    - cron: '0 22 * * *'
  workflow_dispatch:
```

日本のMacから取るBooking.com・一休・Yahoo!トラベルの時刻は、launchd `com.hbconnect.provider-fetch-jp` の `StartCalendarInterval` で変えます（既定は 6:45 / 15:30 JST）。

### 3-4. 一時停止/再開

定期実行がないため、止めたいときは手動実行をしないだけで済みます。Actions画面から無効化する場合は、Actions タブ → 左サイドバー「Coupon Monitor (JTB + KNT)」→ 右上「...」→「Disable workflow」

---

## 4. Google Sheets 連携のセットアップ

### 4-1. Google Cloud でサービスアカウントを作成（初回のみ・約10分）

1. https://console.cloud.google.com/ にアクセス
2. プロジェクト作成（名前: `coupon-monitor` 等）
3. 「APIとサービス」→「ライブラリ」で **Google Sheets API** と **Google Drive API** を有効化
4. 「認証情報」→「+ 認証情報を作成」→「サービスアカウント」作成
5. サービスアカウント → 「キー」タブ → JSON キーをダウンロード
6. サービスアカウントのメールアドレスをメモ

**⚠️ 重要: JSONキーファイルは絶対にGitリポジトリにコミットしないでください。**

### 4-2. スプレッドシートを準備

1. https://sheets.google.com で新規作成
2. 右上「共有」→ サービスアカウントのメールアドレスを「編集者」で追加
3. URLからスプレッドシートIDをメモ（`/d/` と `/edit` の間の文字列）

### 4-3. GitHub にシークレットを登録

https://github.com/hummingbirdconnect-llc/jtb-coupon-monitor/settings/secrets/actions

| Name | Secret |
|------|--------|
| `GOOGLE_SERVICE_ACCOUNT_JSON` | JSONファイルの中身をまるごとコピペ |
| `SPREADSHEET_ID` | スプレッドシートID |
| `GMAIL_ADDRESS` | 通知元Gmailアドレス |
| `GMAIL_APP_PASSWORD` | Gmailアプリパスワード |
| `NOTIFY_EMAIL` | 通知先メールアドレス（カンマ区切りで複数可） |

---

## 5. JTBスクレイピング技術詳細

### HTML構造（2026-02時点）

```html
<div class="c-coupon__item" data-id="XXX" data-category='["宿泊","ツアー"]' data-pref='["全国"]'>
  <div class="c-coupon__head">
    <div class="c-coupon__area">全国</div>
    <div class="c-coupon__price">最大<em>3,000</em>円引<br/>クーポン</div>
  </div>
  <div class="c-coupon__bottom">
    <h3 class="c-coupon__title"><a href="/myjtb/campaign/coupon/detail/XXX/page.asp">...</a></h3>
    <p class="c-coupon__term">予約対象期間：... 宿泊対象期間：...</p>
  </div>
</div>
```

### Stock API

- エンドポイント: `/myjtb/campaign/coupon/api/groupkey-stock?groupkey=ID1,ID2,...`
- レスポンス: `StockFlag=1`（配布中）、`StockFlag=0`（配布終了）
- **重要**: バッチサイズは10件以下にすること。20件以上だと `Result=-20001` エラーになる

---

## 6. トラブルシューティング

| 症状 | 原因 | 対処 |
|------|------|------|
| Actions が失敗 | 権限不足 | `permissions: contents: write` を確認 |
| Sheets更新されない | 認証エラー | `GOOGLE_SERVICE_ACCOUNT_JSON` の中身を再確認 |
| 0件で異常終了 | HTML構造変更 | ソースを確認してCSSセレクタを修正 |
| Stock APIが全件不明 | バッチサイズ超過 | `BATCH_SIZE` が10以下か確認 |
| メール通知が来ない | Gmail設定 | `GMAIL_APP_PASSWORD`（アプリパスワード）を確認 |
| マスター台帳が壊れた | JSONエラー | `master_ids.json` を削除して `--init` で再作成 |
| 1社が「取得失敗」と出る | その会社だけのブロックやページ変更 | 実行は続きます。サマリーの会社名を見て個別に `--provider-id` で再取得 |
| 1社が「要確認（取得数が急減）」 | 取得漏れの疑い | `needs_review_coupons_<日付>.json` と公式ページを見比べる。件数が本当に減っただけなら `python3 <会社>_coupon_monitor.py --init` で今回分を基準として採用（差分ログは出ません） |

---

## 7. ファイル構成

```
jtb-coupon-monitor/
├── .github/
│   └── workflows/
│       └── coupon-monitor.yml       ← GitHub Actions 設定
├── jtb_coupon_monitor.py            ← JTBスクレイピング（CSSセレクタ方式 + Stock API）
├── knt_coupon_monitor.py            ← KNTスクレイピング
├── export_to_sheets.py              ← Google Sheets 書き出し（4シート）
├── daily_diff_notifier.py           ← 差分通知メール送信
├── requirements.txt                 ← Python依存パッケージ
├── .gitignore
└── jtb_coupon_data/                 ← 自動生成
│   ├── master_ids.json              ← JTBクーポンID台帳
│   ├── change_log.json              ← 変動ログ（90日ローリング）
│   ├── coupons_YYYY-MM-DD.json      ← 日次データ（30日保持）
│   └── report_YYYY-MM-DD.md         ← 日次レポート（30日保持）
└── knt_coupon_data/                 ← 自動生成
    ├── master_ids.json
    ├── change_log.json
    ├── coupons_YYYY-MM-DD.json
    └── report_YYYY-MM-DD.md
```

---

## 8. コスト

OpenAI APIは使用しません。Codex定期実行はChatGPT/Codex契約内の利用枠を使います。

| 項目 | コスト |
|------|--------|
| GitHub Actions | 無料（月2,000分。本ツールは月90分程度） |
| Google Cloud | 無料 |
| Google Sheets API | 無料（1日300リクエスト。本ツールは約8リクエスト/日） |
| Gmail SMTP | 無料（1日500通。本ツールは最大1通/日） |
| OpenAI API | 未使用 |
| Codex定期実行 | ChatGPT/Codex契約の利用上限に従う |

## お得情報一覧と掲載状況

ダッシュボードの「お得情報一覧」で会社・特典の種類・情報源・X投稿・公開記事を組み合わせて絞り込めます。名称を開くと出典、対象期間、投稿や記事のリンク、照合日が表示されます。「配布中」などは取得時の状態です。

### AIで調べた案件を追加する

既存の監視結果と、登録会社の `discovery_hints/<会社ID>/hints_*.json` の全履歴を読み込みます。別のAIで集めたものは `ai_intake/<会社ID>/<日付>-<調査名>.json` に同じ形式で追加します。会社IDは `config/provider_registry.json` の値を使います。過去のファイルを上書きせず、別名で追加できます。

下記は形式の例です。名称、日付、出典、条件には実際に調べた内容を入れます。

```json
{
  "generated_at": "2026-11-18",
  "candidates": [{
    "title": "公式に記載された特典名",
    "kind": "sale",
    "official_url": "https://example.com/offers/autumn/",
    "found_url": "https://example.com/offers/autumn/",
    "observed_date": "2026-11-18",
    "evidence": "対象商品と適用条件",
    "discount": "確認した割引額",
    "period": "確認した予約期間"
  }]
}
```

種別には `coupon`・`sale`・`points`・`member_benefit`・`campaign`・`other` を使えます。同じ会社・名称・URLの観測をまとめ、最新の調査内容を表示します。JTB個別ページは同じクーポンを示すURLも使います。一覧ページしか共通しない案件は分けます。

### Xと記事の記録を更新する

Macで `python3 sync_deal_coverage.py --workspace /path/to/vault_box` を実行した後、`python3 generate_dashboard.py` で画面を更新します。MacのHIS監視は前者を、全社監視は当日のX下書き生成後に後者を実行します。Mac上の作業場を移した場合はリポジトリ変数 `DEAL_EDITORIAL_WORKSPACE` で指定できます。

- Xは各サイトの監視ツールが生成した下書きと、ウェルトリップの取材・投稿記録を使います。「投稿済み」には実績と結び付いた公開投稿、または担当者が登録した公開投稿のURLが必要です。下書きしか見つからない場合は「下書きのみ」です。
- ほかの自社アカウントの投稿も追跡できます。`editorial_data/publications.json` に `[{"key":"案件詳細にある案件ID","site":"アカウント名","date":"YYYY-MM-DD","url":"公開投稿のURL"}]` の形式で記録を追加し、再生成します。
- 記事は登録した3サイトの公開本文を認証付きで取得します。同じ会社で一意の名称かコードを照合し、一致した記事に確認日と根拠を付けます。「本文に一致なし」は登録記事での照合結果です。言い換えた紹介や別記事への掲載、割引条件が最新版かどうかは別途確認が必要です。
- Xの投稿本文、非公開下書きURL、WordPressの本文、認証情報は掲載記録へ保存しません。GitHub Pagesに公開すると、案件ごとの下書きの有無と公開記事・投稿へのリンクが閲覧者に表示されます。

### ウェルトリップと屋久島ファンのクーポン記事の更新

「クーポン記事の更新」で、両サイトを切り替え、公開本文の条件変更、朝夕の作業での公開更新、下書き保存を記事単位で確認できます。公式に条件が変わったか、現在の全案件が記事に載ったかの判定は含みません。

- 公開記事の最終編集はWordPressの日時です。クーポン条件の変更日は、現在の公開本文とつながる直近8版の保存履歴を比べ、金額・期間・枚数・コードの差を確認できた回の日時です。判定できない記事には理由が出ます。
- 朝夕の作業による公開更新は、完了した回の変更前と再取得後の本文が異なり、クーポン欄の検査結果と一致した場合に表示します。下書き保存は別に表示します。金額などが同じまま説明だけ変わった場合も、作業記録があればその記録を確認できます。
- 下書きは元記事の名前・専用のスラッグ・指定された元記事番号、または朝夕の作業記録で元記事と結び付けます。公開画面に下書きの本文・管理画面URLは含めません。
- 掲載状況の通常の同期で更新します。履歴だけを再取得する場合は `python3 sync_deal_coverage.py --workspace /path/to/vault_box --article-updates-only` の後に `python3 generate_dashboard.py` を実行します。作業履歴が標準の場所以外にある場合は `--coupon-runs` で指定します。
