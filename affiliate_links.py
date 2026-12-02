#!/usr/bin/env python3
"""会社別のASP計測リンク（アフィリエイト用の計測付きリンク）設定の読み込み。

ダッシュボードでは「ASP計測リンク」と呼ぶ。すでにアフィリエイト化済みのリンクなので、
記事作成時にこの列や詳細URLをさらにアフィリエイト化しない。

設定ファイルの置き場（後ろほど優先して上書き）:
1. ``config/<provider_id>_affiliate_links.json``（HIS / JTB / KNT の従来の置き場。
   GitHub Actions では Secrets ``HIS_AFFILIATE_CONFIG`` などから戻す）
2. ``config/affiliate_links/<provider_id>.json``（全社共通の新しい置き場。
   GitHub Actions では Secrets ``AFFILIATE_LINKS_CONFIG`` から戻す）

両方あるときは、項目（``category_links`` / ``page_links`` など）ごとに 2 が 1 を上書きする。

ファイルの形は従来と同じ ``category_links`` + ``keyword_overrides``。
ASP（afb・バリューコマース・A8 など）の違いはURL文字列だけで吸収し、``pixel`` は任意。

HIS だけは分類・語でリンクを選ばない（2026-11-28 本人決定）。券が載っている
ページ（詳細URL）から ``page_links`` の表を引き、サイト別のリンクを返す::

    "page_links": [
      {
        "page_url": "https://www.his-j.com/campaign/shisaku/",
        "page_name": "HISクーポン一覧",
        "links": {"yakushimafan": "https://t.afi-b.com/...", "welltrip": "https://t.afi-b.com/..."}
      }
    ]

表に無いページの券は「未設定」とし、分類・語の決まりへは戻らない。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent
LINKS_DIR = ROOT / "config" / "affiliate_links"
TEMPLATE_PATH = LINKS_DIR / "_template.json"

# 掲載ページの表でリンクを選ぶ会社（分類・語の決まりは使わない）
PAGE_LINK_PROVIDERS = frozenset({"his"})
# サイトの内部名と画面の呼び名（並びはダッシュボードの列の並び）
PAGE_LINK_SITES: tuple[tuple[str, str], ...] = (
    ("yakushimafan", "屋久島ファン"),
    ("welltrip", "ウェルトリップ"),
)
PAGE_STATUS_SET = "設定済み"
PAGE_STATUS_NO_TABLE = "未設定（ページ表なし）"
PAGE_STATUS_NO_PAGE = "未設定（掲載ページ不明）"
PAGE_STATUS_NOT_IN_TABLE = "未設定（表に無いページ）"

# 表の雛形に入れる既知のページ（リンクは本人が入れる）
PAGE_LINK_SKELETONS: dict[str, list[dict[str, str]]] = {
    "his": [
        {"page_url": "https://www.his-j.com/campaign/shisaku/", "page_name": "HISクーポン一覧"},
        {
            "page_url": "https://www.his-j.com/coupon/chugoku/coupon_line_chugoku.html",
            "page_name": "HIS中四国発 LINE新規会員限定クーポン",
        },
    ],
}


def config_paths(provider_id: str) -> list[Path]:
    """実在する設定ファイルを、読む順（後ろほど優先）で返す。"""
    candidates = [
        ROOT / "config" / f"{provider_id}_affiliate_links.json",
        LINKS_DIR / f"{provider_id}.json",
    ]
    return [path for path in candidates if path.exists()]


def config_path(provider_id: str) -> Path | None:
    """いちばん優先される設定ファイルの実在パスを返す。無ければ None。"""
    paths = config_paths(provider_id)
    return paths[-1] if paths else None


def _read_config(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def load_affiliate_config(provider_id: str) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for path in config_paths(provider_id):
        merged.update(_read_config(path))
    return merged


def uses_page_links(provider_id: str | None) -> bool:
    return bool(provider_id) and provider_id in PAGE_LINK_PROVIDERS


def normalize_page_url(url: Any) -> str:
    """掲載ページの照合用にURLをそろえる（ホストは小文字、クエリ・#・末尾の / は外す）。"""
    if not isinstance(url, str) or not url.strip():
        return ""
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return ""
    host = parts.hostname.lower()
    if parts.port:
        host = f"{host}:{parts.port}"
    path = parts.path or "/"
    if path != "/":
        path = path.rstrip("/")
    return urlunsplit(("https", host, path, "", ""))


def page_link_table(config: dict[str, Any]) -> list[dict[str, Any]]:
    """設定の ``page_links`` を、照合に使える行だけにそろえて返す。"""
    table = []
    for entry in config.get("page_links") or []:
        if not isinstance(entry, dict):
            continue
        key = normalize_page_url(entry.get("page_url"))
        if not key:
            continue
        raw_links = entry.get("links") if isinstance(entry.get("links"), dict) else {}
        links = {}
        for site, _label in PAGE_LINK_SITES:
            value = raw_links.get(site)
            links[site] = value.strip() if isinstance(value, str) and value.strip().startswith("https://") else ""
        table.append(
            {
                "page_url": str(entry.get("page_url")).strip(),
                "page_key": key,
                "page_name": str(entry.get("page_name") or "").strip(),
                "links": links,
            }
        )
    return table


def page_link_problems(config: dict[str, Any]) -> list[str]:
    """表の書き方の問題（リンクの中身は書かない）。"""
    problems = []
    seen: dict[str, int] = {}
    for index, entry in enumerate(config.get("page_links") or [], start=1):
        if not isinstance(entry, dict):
            problems.append(f"{index}行目: 形が違います")
            continue
        key = normalize_page_url(entry.get("page_url"))
        if not key:
            problems.append(f"{index}行目: page_url がありません")
            continue
        if key in seen:
            problems.append(f"{index}行目: {key} は {seen[key]}行目と重なっています")
        seen.setdefault(key, index)
        if not str(entry.get("page_name") or "").strip():
            problems.append(f"{index}行目: page_name がありません（{key}）")
        raw_links = entry.get("links") if isinstance(entry.get("links"), dict) else {}
        for site, label in PAGE_LINK_SITES:
            value = raw_links.get(site)
            if not isinstance(value, str) or not value.strip():
                problems.append(f"{index}行目: {label}のリンクがありません（{key}）")
            elif not value.strip().startswith("https://"):
                problems.append(f"{index}行目: {label}のリンクが https で始まりません（{key}）")
        for site in raw_links:
            if site not in dict(PAGE_LINK_SITES):
                problems.append(f"{index}行目: 知らないサイト名 {site}（{key}）")
    return problems


def missing_site_status(labels: list[str]) -> str:
    return f"未設定（{'・'.join(labels)}のリンクなし）"


def resolve_page_link(detail_url: Any, table: list[dict[str, Any]]) -> dict[str, Any]:
    """券の掲載ページ（詳細URL）から、ページ名・サイト別リンク・状態を返す。

    表に無いページは「未設定」。分類・語の決まりへは戻らない。
    """
    empty_links = {site: "" for site, _label in PAGE_LINK_SITES}
    if not table:
        return {"page_name": "", "links": dict(empty_links), "status": PAGE_STATUS_NO_TABLE}
    key = normalize_page_url(detail_url)
    if not key:
        return {"page_name": "", "links": dict(empty_links), "status": PAGE_STATUS_NO_PAGE}
    for entry in table:
        if entry["page_key"] == key:
            links = {site: entry["links"].get(site, "") for site, _label in PAGE_LINK_SITES}
            missing = [label for site, label in PAGE_LINK_SITES if not links[site]]
            status = missing_site_status(missing) if missing else PAGE_STATUS_SET
            return {"page_name": entry["page_name"], "links": links, "status": status}
    return {"page_name": "", "links": dict(empty_links), "status": PAGE_STATUS_NOT_IN_TABLE}


def has_links(config: dict[str, Any]) -> bool:
    """URLが1つでも入っているか（枠だけの空ファイルは False）。"""
    for link in (config.get("category_links") or {}).values():
        if isinstance(link, dict) and link.get("url"):
            return True
    for override in config.get("keyword_overrides") or []:
        if isinstance(override, dict) and override.get("url"):
            return True
    for entry in page_link_table(config):
        if any(entry["links"].values()):
            return True
    return False


def affiliate_setup_status(provider_id: str) -> str:
    """ダッシュボード表示用: 設定済み / 枠のみ / なし。"""
    if not config_paths(provider_id):
        return "なし"
    config = load_affiliate_config(provider_id)
    if uses_page_links(provider_id):
        table = page_link_table(config)
        if not table:
            return "掲載ページの表なし"
        return f"掲載ページの表 {len(table)}ページ"
    return "設定済み" if has_links(config) else "枠のみ（URL未設定）"


def resolve_affiliate_url(
    coupon: dict[str, Any], config: dict[str, Any], provider_id: str | None = None
) -> str:
    """クーポン1件に対応するアフィリエイトURLを返す。設定が無ければ空文字。

    掲載ページの表で選ぶ会社（HIS）は、ここでは何も返さない（分類・語の決まりへ戻らない）。
    """
    if uses_page_links(provider_id):
        return ""
    if not has_links(config):
        return ""
    from table_renderer import _get_affiliate_link

    url, _pixel = _get_affiliate_link(coupon, config)
    return url


def ensure_skeletons(provider_ids: list[str]) -> list[Path]:
    """枠だけの設定ファイルを作る（既存ファイルは触らない）。"""
    LINKS_DIR.mkdir(parents=True, exist_ok=True)
    template = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8")) if TEMPLATE_PATH.exists() else {}
    created = []
    for provider_id in provider_ids:
        path = LINKS_DIR / f"{provider_id}.json"
        if path.exists() or config_path(provider_id):
            continue
        payload = dict(template)
        payload["_provider_id"] = provider_id
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        created.append(path)
    return created


def write_page_link_skeleton(provider_id: str) -> Path | None:
    """掲載ページの表の雛形を ``config/affiliate_links/<id>.json`` に作る（既存は触らない）。"""
    pages = PAGE_LINK_SKELETONS.get(provider_id)
    path = LINKS_DIR / f"{provider_id}.json"
    if not pages or path.exists():
        return None
    LINKS_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "_comment": "券が載っているページごとのリンク表。links にサイト別のリンクを入れる。Gitへ入れない。",
        "_usage": "page_url は券の詳細URLと同じページ。page_name は読者に見せるページ名。表に無いページの券は記事へ入れない。",
        "_provider_id": provider_id,
        "page_links": [
            {**page, "links": {site: "" for site, _label in PAGE_LINK_SITES}} for page in pages
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def secret_payload() -> dict[str, Any]:
    """Secrets ``AFFILIATE_LINKS_CONFIG`` に入れる「会社ID → 設定」のJSON。"""
    payload = {}
    for path in sorted(LINKS_DIR.glob("*.json")):
        if path.name.startswith("_"):
            continue
        payload[path.stem] = _read_config(path)
    return payload


def check_report(provider_id: str) -> list[str]:
    """表の行数と問題だけを返す（リンクの中身は出さない）。"""
    config = load_affiliate_config(provider_id)
    lines = [f"{provider_id}: 設定ファイル {len(config_paths(provider_id))}本"]
    if uses_page_links(provider_id):
        table = page_link_table(config)
        lines.append(f"掲載ページの表: {len(table)}ページ")
        for entry in table:
            have = [label for site, label in PAGE_LINK_SITES if entry["links"].get(site)]
            lines.append(f"- {entry['page_name'] or '（名前なし）'} {entry['page_key']}: リンクあり＝{'・'.join(have) or 'なし'}")
        lines.extend(f"問題: {problem}" for problem in page_link_problems(config))
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("provider_ids", nargs="*", help="枠を作る会社ID（省略時は全社）")
    parser.add_argument("--page-skeleton", metavar="ID", help="掲載ページの表の雛形を作る（例: his）")
    parser.add_argument("--check", metavar="ID", help="表の行数と問題だけを表示する（リンクは出さない）")
    parser.add_argument(
        "--secret-payload",
        action="store_true",
        help="Secrets AFFILIATE_LINKS_CONFIG 用のJSONを標準出力へ出す（gh secret set へ直接渡す）",
    )
    args = parser.parse_args(argv)

    if args.secret_payload:
        if sys.stdout.isatty():
            print("画面には出しません。| gh secret set AFFILIATE_LINKS_CONFIG へ渡してください。", file=sys.stderr)
            return 2
        sys.stdout.write(json.dumps(secret_payload(), ensure_ascii=False))
        return 0
    if args.check:
        print("\n".join(check_report(args.check)))
        return 1 if page_link_problems(load_affiliate_config(args.check)) else 0
    if args.page_skeleton:
        path = write_page_link_skeleton(args.page_skeleton)
        print(f"created: {path.relative_to(ROOT)}" if path else "作りませんでした（既にあるか、雛形の無い会社）")
        return 0

    ids = args.provider_ids
    if not ids:
        registry = json.loads((ROOT / "config" / "provider_registry.json").read_text(encoding="utf-8"))
        ids = [provider["id"] for provider in registry["providers"]]
    for path in ensure_skeletons(ids):
        print(f"created: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
