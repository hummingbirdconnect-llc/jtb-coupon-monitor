# 会社別ASP計測リンク設定（アフィリエイト用）

- ダッシュボードの「ASP計測リンク」列と全社一覧の「ASP設定」列は、ここの設定から作られます。ASP計測リンクは **すでにアフィリエイト化済み** のリンクです。記事にはそのまま貼り、詳細URL（公式ページ）を別途アフィリエイト化しないでください。
- 1社1ファイル。ファイル名は `config/provider_registry.json` の会社ID（例: `relux.json`）。
- 形は `_template.json` と同じ。`category_links.default.url` に貼れば、その会社の全クーポンに効きます。
- URLを入れたファイルはGitへ入れません（`.gitignore` 済み）。GitHub Actions では Secrets `AFFILIATE_LINKS_CONFIG`（会社ID→設定 のJSON）から復元します。
- HIS / JTB / KNT は従来の `config/<id>_affiliate_links.json` のままで動きます。
- 両方の置き場にファイルがあれば、項目ごとに `config/affiliate_links/<id>.json` の値が勝つ形です。
- 枠だけ作り直すとき: `python affiliate_links.py relux booking ...`（既存ファイルは上書きしません）

## HIS は「掲載ページ」の表でリンクを選ぶ（2026-11-28）

HIS の券では、分類（海外ツアーなど）や語（韓国など）でリンクを選ぶことはしません。券が載っているページ（ダッシュボードの「詳細URL」）をもとに、次の表からサイト別のリンクを選ぶ決まりです。

```json
{
  "page_links": [
    {
      "page_url": "https://www.his-j.com/campaign/shisaku/",
      "page_name": "HISクーポン一覧",
      "links": { "yakushimafan": "https://…", "welltrip": "https://…" }
    }
  ]
}
```

- `page_url` には、券の詳細URLと同じページを書きます。照合では、クエリ・`#`・末尾の `/` を無視します。
- `page_name` は、読者に見せるページ名です。
- ダッシュボードの HIS の行に加わる列は「掲載ページ」「リンク設定」「ASP計測リンク（屋久島ファン）」「ASP計測リンク（ウェルトリップ）」の4つです。
- 表に無いページの券は「未設定」と表示され、その件数が HIS の欄の上と全社サマリーに出ます。
- HIS の「ASP計測リンク」（サイト名の無い列）は空のまま。分類・語の決まりへ戻らないためです。
- クーポン一覧の外のページ（中四国LINEなど）は `his_extra_pages.py` が見張り、結果を `his_coupon_data/extra_pages_latest.json` へ保存します。ダッシュボードでは「クーポン一覧の外のページの券」という別の表になります。
- 雛形づくりのコマンドは `python affiliate_links.py --page-skeleton his` です。`config/affiliate_links/his.json` ができ、既存のファイルは上書きしません。
- 点検には `python affiliate_links.py --check his` を使います。リンクの中身は画面に出しません。
- Secrets への反映は `python affiliate_links.py --secret-payload | gh secret set AFFILIATE_LINKS_CONFIG` で行えます。中身は画面に出ません。
- Secrets を戻さずに作り直した回（手元の監査など）でも、前回のダッシュボードの値を1回分だけ引き継げます。そのときは、表の出どころに「前回のダッシュボードから引き継ぎ」と表示されます。
