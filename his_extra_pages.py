#!/usr/bin/env python3
"""HISのクーポン一覧（campaign/shisaku）の外にある券のページを見張る。

2026-11-28 本人決定「見張っていないページは監視に足す」。券ごとの「載っているページ」を
ダッシュボードの詳細URLに正しく残し、そのページへ飛ぶリンクを表から引けるようにする。

- 取得は静的HTMLの読み取りだけ（ログイン・フォーム送信なし）。
- 結果は ``his_coupon_data/extra_pages_latest.json`` に置く。日次の ``coupons_*.json``
  （一覧ページの券）には混ぜない。記事用HTML・X・WordPressフィードはこのファイルを読まない。
- ページの取得や読み取りに失敗したときは、そのページの前回分の券を残し、失敗を記録する。

使い方:
  python his_extra_pages.py          # 取得して保存
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

JST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent
EXTRA_PAGES_FILE = ROOT / "his_coupon_data" / "extra_pages_latest.json"
USER_AGENT = (
    "Mozilla/5.0 (compatible; HBConnectCouponMonitor/2.0; "
    "+https://hummingbirdconnect-llc.github.io/jtb-coupon-monitor/dashboard/)"
)
SCHEMA_VERSION = 1

# 見張るページ（クーポン一覧の外）。parser はこのファイルの読み取り関数の名前。
EXTRA_PAGES: tuple[dict[str, str], ...] = (
    {
        "url": "https://www.his-j.com/coupon/chugoku/coupon_line_chugoku.html",
        "label": "HIS中四国発 LINE新規会員限定クーポン",
        "area": "中四国発着",
        "parser": "landing_coupon_page",
    },
)

CODE_PATTERN = re.compile(r"^[A-Z0-9]{6,32}$")
PERIOD_PATTERN = re.compile(
    r"(\d{4})/(\d{1,2})/(\d{1,2})(?:\s+\d{1,2}:\d{2})?\s*[～〜~]\s*(\d{4})/(\d{1,2})/(\d{1,2})(?:\s+\d{1,2}:\d{2})?"
)


def now_jst() -> datetime:
    return datetime.now(JST)


def _text(node) -> str:
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip() if node else ""


def _id_for(page_url: str, title: str, codes: list[str]) -> str:
    import hashlib

    raw = f"{page_url}_{title}_{'/'.join(codes)}"
    return hashlib.md5(raw.encode()).hexdigest()[:12]


def booking_end_date(period: str):
    match = PERIOD_PATTERN.search(period or "")
    if not match:
        return None
    year, month, day = (int(value) for value in match.groups()[3:])
    try:
        return datetime(year, month, day, tzinfo=JST).date()
    except ValueError:
        return None


def parse_landing_coupon_page(html: str, page: dict[str, str], checked_at: str) -> list[dict[str, Any]]:
    """``section.hwiCoupon`` 型の券ページ（中四国LINEなど）を読む。

    1つの見出し（h3）＝1件。見出しの下の各段（旅行代金の条件・割引・予約期間・コード）を
    coupon_codes に入れる。注釈の中に隠れた店舗用コードは読まない。
    """
    from bs4 import BeautifulSoup, Comment

    soup = BeautifulSoup(html, "html.parser")
    today = datetime.fromisoformat(checked_at).date() if checked_at else now_jst().date()
    # 利用者の条件（例「LINE登録された方のみ割引適用されます。」）は公式の文をそのまま残す
    member_note = next(
        (
            re.sub(r"\s+", " ", str(text)).strip()
            for text in soup.find_all(string=re.compile("LINE登録"))
            if not isinstance(text, Comment) and text.parent and text.parent.name not in {"script", "style"}
        ),
        "",
    )
    coupons = []
    for section in soup.select("section.hwiCoupon"):
        heading = section.find(["h2", "h3"])
        title = _text(heading)
        tiers = section.select(".coupon-title")
        if not title or not tiers:
            continue
        codes = []
        periods = []
        for tier in tiers:
            small = tier.find("small")
            label = _text(small)
            own_text = " ".join(
                str(piece).strip()
                for piece in tier.find_all(string=True, recursive=False)
                if str(piece).strip()
            )
            condition = f"{label}{own_text}".strip()
            image = tier.select_one(".discount img")
            discount = (image.get("alt") or "").strip() if image else _text(tier.select_one(".discount"))
            date_node = tier.select_one(".date")
            period = _text(date_node).replace("予約期間", "").strip()
            code_node = tier.select_one(".idText b")
            code = _text(code_node)
            if not CODE_PATTERN.match(code):
                continue
            codes.append({"code": code, "condition": condition, "discount": discount})
            if period:
                periods.append(period)
        if not codes:
            continue
        period = periods[0] if periods and len(set(periods)) == 1 else " / ".join(dict.fromkeys(periods))
        end = booking_end_date(period)
        status = "配布終了" if end and end < today else "配布中"
        discount = " / ".join(
            f"{item['condition']}: {item['discount']}" if item["condition"] else item["discount"]
            for item in codes
        )
        coupons.append(
            {
                "id": _id_for(page["url"], title, [item["code"] for item in codes]),
                "category": page["label"],
                "title": title,
                "discount": discount,
                "stock_status": status,
                "booking_period": period,
                "coupon_codes": codes,
                "target": member_note,
                "official_area": page.get("area", ""),
                "official_checked_at": checked_at,
                "source_url": page["url"],
                "source_type": "official_static_page",
                "fetch_method": "requests_static_html",
                "confidence": "公式ページ取得",
            }
        )
    return coupons


PARSERS: dict[str, Callable[[str, dict[str, str], str], list[dict[str, Any]]]] = {
    "landing_coupon_page": parse_landing_coupon_page,
}


def http_get(url: str) -> tuple[int, str]:
    import requests

    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30, allow_redirects=False)
    response.encoding = response.apparent_encoding if not response.encoding else response.encoding
    text = response.content.decode("utf-8-sig", errors="replace")
    return response.status_code, text


def load_previous(path: Path = EXTRA_PAGES_FILE) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def collect(
    pages: tuple[dict[str, str], ...] = EXTRA_PAGES,
    fetch: Callable[[str], tuple[int, str]] = http_get,
    previous: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """見張るページを順に読み、ページごとの結果をまとめる。失敗したページは前回分を残す。"""
    checked_at = (now or now_jst()).isoformat(timespec="seconds")
    previous_pages = {item.get("url"): item for item in (previous or {}).get("pages", []) if isinstance(item, dict)}
    results = []
    for page in pages:
        before = previous_pages.get(page["url"], {})
        entry = {
            "url": page["url"],
            "label": page["label"],
            "checked_at": checked_at,
            "ok": False,
            "error": "",
            "last_success_at": before.get("last_success_at", ""),
            "coupons": before.get("coupons", []),
        }
        try:
            status, html = fetch(page["url"])
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            coupons = PARSERS[page["parser"]](html, page, checked_at)
            if not coupons:
                raise RuntimeError("券を読み取れませんでした（ページの形が変わった可能性）")
        except Exception as exc:  # 1ページの失敗で全体を止めない
            entry["error"] = f"{type(exc).__name__}: {exc}"[:300]
        else:
            entry.update({"ok": True, "last_success_at": checked_at, "coupons": coupons})
        results.append(entry)
    return {"schema_version": SCHEMA_VERSION, "generated_at": checked_at, "pages": results}


def save(payload: dict[str, Any], path: Path = EXTRA_PAGES_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def update(path: Path = EXTRA_PAGES_FILE, fetch: Callable[[str], tuple[int, str]] = http_get) -> dict[str, Any]:
    payload = collect(fetch=fetch, previous=load_previous(path))
    save(payload, path)
    for page in payload["pages"]:
        mark = "✅" if page["ok"] else "⚠️"
        detail = f"{len(page['coupons'])}件" if page["ok"] else f"取得失敗（前回分{len(page['coupons'])}件を残す）: {page['error']}"
        print(f"  {mark} 一覧の外のページ {page['label']}: {detail}")
    return payload


def load_extra_coupons(path: Path = EXTRA_PAGES_FILE) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """ダッシュボード用: (券の一覧, ページごとの状態) を返す。"""
    data = load_previous(path)
    coupons = []
    pages = []
    for page in data.get("pages", []):
        if not isinstance(page, dict):
            continue
        page_coupons = [coupon for coupon in page.get("coupons", []) if isinstance(coupon, dict)]
        coupons.extend(page_coupons)
        pages.append(
            {
                "url": page.get("url", ""),
                "label": page.get("label", ""),
                "checked_at": page.get("checked_at", ""),
                "last_success_at": page.get("last_success_at", ""),
                "ok": bool(page.get("ok")),
                "error": page.get("error", ""),
                "count": len(page_coupons),
            }
        )
    return coupons, pages


if __name__ == "__main__":
    update()
    sys.exit(0)
