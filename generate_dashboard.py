#!/usr/bin/env python3
"""
クーポン監視ダッシュボード HTML 生成スクリプト。

`config/provider_registry.json` を正本として、日次取得済みの会社、
coupon-master由来の暫定データ、未整備の会社を同じダッシュボードに集約する。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from deal_catalog import build_catalog
from deal_regions import AREA_CATALOG, extract_regions
from article_watch import load_article_watch
from his_regions import coupon_region_codes
from affiliate_links import (
    PAGE_LINK_SITES,
    PAGE_STATUS_SET,
    affiliate_setup_status,
    load_affiliate_config,
    normalize_page_url,
    page_link_table,
    resolve_affiliate_url,
    resolve_page_link,
    uses_page_links,
)
from grok_deal_discovery import latest_hints_file

JST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent
REGISTRY = ROOT / "config" / "provider_registry.json"
CHECK_STATUS_ROOT = ROOT / "provider_check_data"
AUDIT_QUEUE_ROOT = ROOT / "codex_audit_queue"
AUDIT_RESULT_ROOT = ROOT / "codex_audit_results"
AUDIT_LEDGER = ROOT / "codex_audit_data" / "applied-candidates.json"
HINTS_ROOT = ROOT / "discovery_hints"
HINT_RECENT_DAYS = 7
WORKFLOW_URL = "https://github.com/hummingbirdconnect-llc/jtb-coupon-monitor/actions/workflows/coupon-monitor.yml"
REPOSITORY = "hummingbirdconnect-llc/jtb-coupon-monitor"
DOC_BASE = f"https://github.com/{REPOSITORY}/blob/main"
DASHBOARD_SCHEMA_VERSION = 1
RECENT_DAY_FILTERS = [
    ("today", "今日", 0),
    ("yesterday", "昨日", 1),
    ("day_before_yesterday", "一昨日", 2),
    ("three_days_ago", "3日前", 3),
    ("four_days_ago", "4日前", 4),
    ("five_days_ago", "5日前", 5),
    ("six_days_ago", "6日前", 6),
]

COVERAGE_LABELS = {
    "auto_daily": "自動取得",
    "auto_on_demand": "自動取得（指定時のみ）",
    "official_codex": "公式取得＋Codex監査",
    "official_on_demand": "公式取得（指定時のみ）＋Codex監査",
    "master_import": "手元マスター",
    "manual_queue": "半自動確認待ち",
    "article_exists": "記事あり・取得未整備",
    "external_daily": "朝の収集（公式で確認済み）の取り込み",
    "not_started": "未着手",
}

MANUAL_ACCESS_LABELS = {
    "login_required": "ログイン確認待ち",
    "session_or_dynamic": "ログイン・画面確認待ち",
    "dynamic_browser": "画面確認待ち",
}

# 掲載ページの表でリンクを選ぶ会社（HIS）の列。記事を作る道具はこの列の値だけを使う。
PAGE_NAME_COLUMN = "掲載ページ"
PAGE_STATUS_COLUMN = "リンク設定"
PAGE_LINK_COLUMNS = {site: f"ASP計測リンク（{label}）" for site, label in PAGE_LINK_SITES}
PREVIOUS_DASHBOARD = ROOT / "dashboard" / "latest.json"
EXTRA_PAGE_PROVIDERS = {"his"}

JTB_CATEGORY_COLUMNS = ["記事カテゴリ", "分類根拠", "予約対象地域", "利用者条件", "利用可能プラン", "予約方法", "対象ブランド", "割引の条件"]

COMMON_COLUMNS = [
    "公式表示",
    "公式画像",
    "表示タブ",
    "表示地域",
    "公式確認時刻",
    "詳細URL",
    PAGE_NAME_COLUMN,
    PAGE_STATUS_COLUMN,
    *PAGE_LINK_COLUMNS.values(),
    "ASP計測リンク",
    "タイトル",
    "カテゴリ",
    "種別",
    "ID",
    "割引額",
    "配布状況",
    "残り枚数",
    "対象商品",
    "予約対象地域",
    "記事カテゴリ",
    "分類根拠",
    "利用者条件",
    "利用可能プラン",
    "予約方法",
    "対象ブランド",
    "割引の条件",
    "予約期間",
    "出発/宿泊期間",
    "クーポンコード",
    "パスワード",
    "データ元",
    "取得方法",
    "確度",
    "条件",
]

SUMMARY_COLUMNS = [
    "会社",
    "監視区分",
    "対象サイト",
    "分類",
    "監視頻度",
    "取得状態",
    "件数",
    "配布中",
    "配布終了",
    "要確認",
    "公式画面表示",
    "HTML内非表示",
    "画面確認日時",
    "公式取得日時",
    "最終深掘り日",
    "URL確認日時",
    "データ日",
    "鮮度",
    "Codex監査",
    "監査待ち",
    "最新データ",
    "データ元",
    "ASP設定",
    "次アクション",
]

HINT_COLUMNS = ["会社", "状態", "題名", "種別", "確度", "見つけた場所", "公式URL", "根拠", "割引・コード", "期間", "観測日", "登録用の雛形"]
HINT_KIND_LABELS = {
    "coupon": "クーポン",
    "sale": "セール",
    "campaign": "キャンペーン",
    "points": "ポイント",
    "member_benefit": "会員特典",
    "other": "その他",
}
HINT_STATUS_LABELS = {"new": "新規", "known_title": "既知（題名一致）", "known_url": "既知（URL一致）"}
HINT_CONFIDENCE_LABELS = {"high": "高", "medium": "中", "low": "低"}

LOG_COLUMNS = ["日付", "種別", "カテゴリ", "ID", "タイトル", "エリア/割引"]
RECENT_LOG_COLUMNS = ["対象日", "日付", "会社", "種別", "カテゴリ", "ID", "タイトル", "エリア/割引"]


def load_registry() -> list[dict[str, Any]]:
    with REGISTRY.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    schedule = config.get("schedule") or {}
    daily_ids = set(schedule.get("daily_provider_ids") or [])
    daily_defaults = schedule.get("daily") or {
        "check_frequency": "daily",
        "cadence_days": 1,
        "freshness_sla_hours": 30,
    }
    jp_daily_ids = set(schedule.get("jp_daily_provider_ids") or [])
    jp_daily_defaults = schedule.get("jp_daily") or {
        "check_frequency": "daily",
        "cadence_days": 1,
        "freshness_sla_hours": 30,
        "fetch_location": "jp_mac",
    }
    five_day_ids = set(schedule.get("every_5_days_provider_ids") or [])
    low_defaults = schedule.get("every_5_days") or {
        "check_frequency": "every_5_days",
        "cadence_days": 5,
        "freshness_sla_hours": 144,
    }
    on_demand_defaults = schedule.get("on_demand") or {
        "check_frequency": "on_demand",
        "cadence_days": 0,
        "freshness_sla_hours": 720,
    }
    providers = []
    for raw in config["providers"]:
        provider = dict(raw)
        if provider["id"] in daily_ids:
            defaults = daily_defaults
        elif provider["id"] in jp_daily_ids:
            defaults = jp_daily_defaults
        elif provider["id"] in five_day_ids:
            defaults = low_defaults
        else:
            defaults = on_demand_defaults
        for key, value in defaults.items():
            provider.setdefault(key, value)
        providers.append(provider)
    return providers


def is_on_demand(provider: dict[str, Any]) -> bool:
    return provider.get("check_frequency") == "on_demand" or int(provider.get("cadence_days", 0)) <= 0


def _audit_candidate_sort_key(candidate: dict[str, Any], path: Path) -> tuple[float, str, str]:
    """codex_audit_runner._candidate_sort_key と同じ順（取得時刻・ID・パス）で新しさを決める。"""
    raw_fetched_at = str(candidate.get("fetched_at") or "")
    try:
        fetched_at = datetime.fromisoformat(raw_fetched_at.replace("Z", "+00:00"))
        if fetched_at.tzinfo is None:
            fetched_at = fetched_at.replace(tzinfo=timezone.utc)
        timestamp = fetched_at.timestamp()
    except ValueError:
        timestamp = 0.0
    return timestamp, str(candidate.get("candidate_id") or ""), str(path)


def load_pending_audit_counts() -> dict[str, int]:
    """Codex監査待ち（最新候補に結果も適用も無い）の件数を会社別に数える。

    監査は会社ごとに最新候補だけを読む（codex_audit_runner の latest_per_provider）。
    最新より古い未適用候補はもう読まないので数えず、各社0件か1件になる。
    """
    applied: dict[str, Any] = {}
    if AUDIT_LEDGER.exists():
        try:
            applied = (load_json(AUDIT_LEDGER) or {}).get("candidates") or {}
        except (OSError, json.JSONDecodeError):
            applied = {}
    counts: dict[str, int] = {}
    if not AUDIT_QUEUE_ROOT.exists():
        return counts
    latest: dict[str, tuple[Path, dict[str, Any]]] = {}
    for path in sorted(AUDIT_QUEUE_ROOT.glob("*/*.json")):
        try:
            candidate = load_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        if not candidate.get("candidate_id"):
            continue
        provider_id = str(candidate.get("provider_id") or path.parent.name)
        current = latest.get(provider_id)
        if current is None or _audit_candidate_sort_key(candidate, path) > _audit_candidate_sort_key(
            current[1], current[0]
        ):
            latest[provider_id] = (path, candidate)
    for provider_id, (_, candidate) in latest.items():
        candidate_id = str(candidate["candidate_id"])
        if candidate_id in applied:
            continue
        if (AUDIT_RESULT_ROOT / provider_id / f"{candidate_id}.json").exists():
            continue
        counts[provider_id] = 1
    return counts


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_latest_data(data_dir: str | None) -> tuple[list[dict[str, Any]], str, str]:
    """最新の通常スナップショットを優先し、なければDRY-RUNを読む。"""
    if not data_dir:
        return [], "", ""
    path = ROOT / data_dir
    if not path.exists():
        return [], "", ""

    normal_files = sorted(path.glob("coupons_*.json"), reverse=True)
    if normal_files:
        file_path = normal_files[0]
        return load_json(file_path), file_path.name, "coupons"

    dry_run_files = sorted(path.glob("dry_run_coupons_*.json"), reverse=True)
    if dry_run_files:
        file_path = dry_run_files[0]
        return load_json(file_path), file_path.name, "dry_run"

    return [], "", ""


def load_change_log(data_dir: str | None) -> list[dict[str, Any]]:
    if not data_dir:
        return []
    path = ROOT / data_dir / "change_log.json"
    if not path.exists():
        return []
    return load_json(path)


def load_visual_summary(data_dir: str | None) -> dict[str, Any]:
    """公式画面の表示件数・非表示件数など、最新の目視相当観測を読む。"""
    if not data_dir:
        return {}
    path = ROOT / data_dir / "visual_observation_latest.json"
    if not path.exists():
        return {}
    return load_json(path)


def load_provider_check(provider_id: str) -> dict[str, Any]:
    path = CHECK_STATUS_ROOT / provider_id / "latest.json"
    if not path.exists():
        return {}
    return load_json(path)


def load_official_state(provider_id: str) -> dict[str, Any]:
    path = ROOT / "official_source_data" / provider_id / "state.json"
    if not path.exists():
        return {}
    return load_json(path)


def official_audit_display(
    coverage: str,
    rows: list[dict[str, Any]],
    coupons: list[dict[str, Any]],
    check_status: dict[str, Any],
    state: dict[str, Any],
) -> tuple[str, str, str, str]:
    """監査前・保留を0件と断定せず、件数と監査状態を分けて返す。"""
    if coverage != "official_codex":
        return "confirmed", str(len(rows)), "保存済みデータ", "対象外"

    queued_candidate_id = str(state.get("queued_candidate_id") or "")
    audited_candidate_id = str(state.get("last_audit_candidate_id") or "")
    held_current_candidate = state.get("last_audit_status") == "held" and (
        not queued_candidate_id or queued_candidate_id == audited_candidate_id
    )
    audit_required = bool(check_status.get("codex_audit_required"))

    if held_current_candidate:
        audit_label = "監査保留"
    elif state.get("last_audit_status") == "processed" and not queued_candidate_id:
        audit_label = "監査済み"
    elif audit_required or state.get("last_audit_status") == "pending":
        audit_label = "監査待ち"
    elif state.get("last_audit_status") == "processed" or any(
        coupon.get("source_type") == "official_codex_audit" for coupon in coupons
    ):
        audit_label = "監査済み"
    else:
        audit_label = "監査待ち"

    if rows or state.get("last_audit_status") == "processed":
        detail = "保存済みの監査確定データ"
        if not rows:
            detail = "監査済み・掲載対象なし"
        return "confirmed", str(len(rows)), detail, audit_label
    if held_current_candidate:
        return "held", "保留", "公式根拠または条件が不足", audit_label
    return "pending", "未確定", "Codex監査の確定前", audit_label


def provider_frequency(provider: dict[str, Any]) -> tuple[str, str]:
    frequency = provider.get("check_frequency")
    if not frequency:
        frequency = "daily" if int(provider.get("cadence_days", 5)) == 1 else "every_5_days"
    labels = {
        "daily": "毎日チェック",
        "every_5_days": "5日ごとにチェック",
        "weekly": "5日ごとにチェック（旧設定）",
        "on_demand": "指定時だけ深掘り",
    }
    return frequency, provider.get("check_frequency_label") or labels.get(frequency, frequency)


def freshness_label(value: str) -> str:
    return {
        "fresh": "新鮮",
        "stale": "期限超過",
        "snapshot_only": "旧スナップショット",
        "unknown": "不明",
    }.get(value or "unknown", value or "不明")


def infer_freshness(data_date: str, check_type: str, sla_hours: int) -> str:
    if check_type == "snapshot_url_check":
        return "snapshot_only"
    if check_type not in {"official_monitor", "official_page_candidate"} or not data_date:
        return "unknown"
    try:
        age_hours = (datetime.now(JST).date() - datetime.strptime(data_date, "%Y-%m-%d").date()).days * 24
    except ValueError:
        return "unknown"
    return "fresh" if age_hours <= sla_hours else "stale"


def unchanged_page_confirmed_at(
    check_status: dict[str, Any], data_date: str, pending_audits: int, legacy_used: bool
) -> str:
    """公式ページが反映済みの内容から変わっていないと確かめた取得時刻を返す。

    取得記録が「変更なし」（今のページのhashが監査で反映済みのhashと同じ）で、
    監査待ちが0件、取得日が確定データの日付より新しいときだけ返す。
    """
    if legacy_used or pending_audits:
        return ""
    if check_status.get("check_type") != "official_page_candidate":
        return ""
    if check_status.get("status") != "unchanged":
        return ""
    fetched_at = str(check_status.get("official_fetched_at") or "")
    fetched_date = parse_date_value(fetched_at)
    data_day = parse_date_value(data_date)
    if not fetched_date or not data_day or fetched_date <= data_day:
        return ""
    return fetched_at


def manual_gh_command(provider_id: str, deep: bool = False) -> str:
    command = f"gh workflow run coupon-monitor.yml -R {REPOSITORY} -f provider_id={provider_id}"
    if deep:
        command += " -f deep_dive=true"
    return command


def kippu_import_command() -> str:
    """きっぷの置き場は朝の収集が書く。手で取り込み直すときのコマンド。"""
    return "python3 import_kippu_daily.py --queue ~/agent-tools/coupon-daily/x-queue-extra-$(date +%Y%m%d).json"


def is_external_collected(provider: dict[str, Any]) -> bool:
    """この監視ではなく、外の収集（Macの朝の収集）が書く置き場か。"""
    return provider.get("coverage_status") == "external_daily"


def local_deep_command(provider_id: str) -> str:
    return f"python provider_check_runner.py --provider-id {provider_id} --deep && python generate_dashboard.py"


def first_value(source: dict[str, Any], keys: list[str]) -> str:
    for key in keys:
        value = source.get(key)
        if value is None:
            continue
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)):
            return str(value)
    return ""


def normalize_values(value: Any, item_keys: tuple[str, ...]) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        values = []
        for item in value:
            if isinstance(item, dict):
                item_value = first_value(item, list(item_keys))
                if item_value:
                    values.append(item_value)
            elif item:
                values.append(str(item))
        return " / ".join(dict.fromkeys(values))
    return str(value)


def normalize_codes(value: Any) -> str:
    return normalize_values(value, ("code", "coupon_code"))


def normalize_passwords(coupon: dict[str, Any]) -> str:
    detail = coupon.get("detail_data") or {}
    value = (
        coupon.get("passwords")
        or coupon.get("coupon_passwords")
        or coupon.get("password")
        or coupon.get("coupon_password")
        or detail.get("passwords")
        or detail.get("coupon_passwords")
        or detail.get("password")
        or detail.get("coupon_password")
    )
    return normalize_values(value, ("password", "coupon_password", "value"))


def normalize_conditions(coupon: dict[str, Any]) -> str:
    detail = coupon.get("detail_data") or {}
    parts: list[str] = []
    for value in [coupon.get("conditions"), detail.get("conditions"), detail.get("notes")]:
        if isinstance(value, list):
            parts.extend(str(item) for item in value if item)
        elif value:
            parts.append(str(value))
    for item in coupon.get("coupon_codes") or []:
        if isinstance(item, dict):
            text = "→".join(str(item.get(key, "")) for key in ["condition", "discount"] if item.get(key))
            if text:
                parts.append(text)
    return " / ".join(dict.fromkeys(part.strip() for part in parts if part and part.strip()))


def kind_label(coupon: dict[str, Any]) -> str:
    display_type = first_value(coupon, ["display_type"])
    campaign_type = first_value(coupon, ["type", "campaign_type"])
    if display_type == "campaign" or campaign_type in {"sale", "campaign", "points", "member_benefit", "kippu"}:
        return {
            "sale": "セール",
            "campaign": "キャンペーン",
            "points": "ポイント",
            "member_benefit": "会員特典",
            "kippu": "割引きっぷ",
        }.get(campaign_type, "キャンペーン")
    return "クーポン"


def stock_label(coupon: dict[str, Any]) -> str:
    """公式の在庫APIで取れた残り枚数を「残り / 配布数」で表す。"""
    total = coupon.get("stock_total")
    remaining = coupon.get("stock_remaining")
    if not isinstance(total, int) or not isinstance(remaining, int) or total <= 0:
        return ""
    label = f"{remaining:,} / {total:,}"
    if coupon.get("stock_end_reason"):
        label += f"（{coupon['stock_end_reason']}）"
    return label


def format_coupon_row(
    coupon: dict[str, Any],
    provider: dict[str, Any],
    file_kind: str,
    affiliate_config: dict[str, Any] | None = None,
    page_table: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    detail = coupon.get("detail_data") or {}
    status = first_value(coupon, ["stock_status", "status"]) or "要確認"
    if status == "active":
        status = "配布中"
    elif status in {"ended", "expired"}:
        status = "配布終了"

    source_type = first_value(coupon, ["source_type"]) or first_value(detail, ["source"]) or file_kind
    codes = normalize_codes(coupon.get("coupon_codes") or detail.get("coupon_codes"))
    passwords = normalize_passwords(coupon)
    from jtb_article_categories import classify_coupon
    article_categories, classification_evidence = classify_coupon(coupon) if provider.get("id") == "jtb" else ([], {})
    official_visibility = first_value(coupon, ["official_visibility"])
    if official_visibility == "visible":
        official_visibility = "表示中"
    row = {
        "公式表示": official_visibility,
        "公式画像": first_value(coupon, ["screenshot_url"]),
        "表示タブ": first_value(coupon, ["official_tab"]),
        "表示地域": first_value(coupon, ["official_area"]),
        "公式確認時刻": first_value(coupon, ["official_checked_at"]),
        "詳細URL": first_value(coupon, ["detail_url", "source_url"]),
        "ASP計測リンク": resolve_affiliate_url(coupon, affiliate_config or {}, provider.get("id")),
        "タイトル": first_value(coupon, ["title", "name"]),
        "カテゴリ": first_value(coupon, ["category", "area"]),
        "種別": kind_label(coupon),
        "ID": first_value(coupon, ["id", "coupon_id"]),
        "割引額": first_value(coupon, ["discount"]) or first_value(detail, ["discount"]),
        "配布状況": status,
        "残り枚数": stock_label(coupon),
        "対象商品": first_value(coupon, ["product_type", "type", "target"]) or first_value(detail, ["target_products"]),
        "記事カテゴリ": " / ".join(article_categories),
        "分類根拠": " / ".join(f"{label}: {item['text']}" + (f"（{item['note']}）" if item.get('note') else "") for label, item in classification_evidence.items()),
        "利用者条件": first_value(detail, ["eligible_users"]),
        "利用可能プラン": normalize_codes(detail.get("available_plans")),
        "予約方法": first_value(detail, ["booking_channels"]),
        "対象ブランド": first_value(detail, ["target_brand"]),
        "割引の条件": normalize_codes(detail.get("discount_rules")),
        "予約対象地域": (
            first_value(detail, ["booking_regions"])
            or first_value(coupon, ["booking_regions"])
            or normalize_codes(coupon.get("regions"))
            or first_value(coupon, ["area"])
        ) if provider.get("id") == "jtb" else "",
        "予約期間": first_value(coupon, ["booking_period"]) or first_value(detail, ["booking_period"]),
        "出発/宿泊期間": first_value(coupon, ["travel_period", "stay_period"]) or first_value(detail, ["stay_period"]),
        "クーポンコード": codes,
        "パスワード": passwords,
        "データ元": source_type,
        "取得方法": first_value(coupon, ["fetch_method"]) or ("手元マスター" if source_type == "manual_master" else ""),
        "確度": first_value(coupon, ["confidence"]),
        "条件": normalize_conditions(coupon),
    }
    row["_region_codes"] = (
        coupon_region_codes(coupon) if provider.get("id") == "his" else []
    )
    if uses_page_links(provider.get("id")):
        table = page_table if page_table is not None else page_link_table(affiliate_config or {})
        resolved = resolve_page_link(row["詳細URL"], table)
        row[PAGE_NAME_COLUMN] = resolved["page_name"]
        row[PAGE_STATUS_COLUMN] = resolved["status"]
        for site, column in PAGE_LINK_COLUMNS.items():
            row[column] = resolved["links"][site]
    return row


# 会社ごとの「変化とみなす条件」。既定は今までどおり、記録された種別をそのまま使う。
DEFAULT_CHANGE_RULES: dict[str, Any] = {
    # 配布終了⇄配布再開を、その日の主な変化として数えるか
    "count_status_toggle_as_change": True,
    # 新規として扱うために、公式ページの直近何日分に出ていないことを求めるか（0なら求めない）
    "new_requires_unseen_days": 0,
    # 消失として扱うために、公式ページから消えていることを求めるか
    "gone_requires_unlisted": False,
}


def provider_change_rules(provider: dict[str, Any]) -> dict[str, Any]:
    """レジストリの change_rules を既定値に重ねて返す。"""
    rules = dict(DEFAULT_CHANGE_RULES)
    for key, value in (provider.get("change_rules") or {}).items():
        if key in rules:
            rules[key] = value
    return rules


def load_official_listing_dates(data_dir: str | None) -> dict[str, list[str]]:
    """公式ページの日次スナップショットから、ID→掲載されていた日の一覧を作る。

    公式ページに載っていたかどうかの判断は、監視の差分記録よりこちらを優先する。
    """
    if not data_dir:
        return {}
    directory = ROOT / data_dir
    if not directory.exists():
        return {}
    listing: dict[str, list[str]] = {}
    for path in sorted(directory.glob("coupons_*.json")):
        file_date = parse_date_value(path.name)
        if not file_date:
            continue
        try:
            coupons = load_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        for coupon in coupons if isinstance(coupons, list) else []:
            coupon_id = str(first_value(coupon, ["id", "coupon_id"]) or "")
            if coupon_id:
                listing.setdefault(coupon_id, []).append(file_date.isoformat())
    return listing


def apply_change_rules(
    log_rows: list[dict[str, Any]],
    rules: dict[str, Any],
    listing_dates: dict[str, list[str]],
) -> list[dict[str, Any]]:
    """公式ページの掲載実績に照らして、変化の種別を会社ごとのルールで直す。

    - 掲載が続いたままの配布終了・配布再開は、主な変化から外して在庫の出入りへ回す。
    - 直近の公式データに出ていたIDの「新規」は、初登場ではないので在庫の出入りへ回す。
    - 公式ページにまだ載っているIDの「消失」は、消えていないので在庫の出入りへ回す。
    """
    unseen_days = int(rules.get("new_requires_unseen_days") or 0)
    adjusted = []
    for row in log_rows:
        row = dict(row)
        row.setdefault("_minor", False)
        kind = row.get("_kind", "other")
        coupon_id = str(row.get("ID", ""))
        days = listing_dates.get(coupon_id, [])
        event_date = str(row.get("日付", ""))
        if kind in {"ended", "reopened"} and not rules.get("count_status_toggle_as_change", True):
            row["_minor"] = True
        if kind == "new" and unseen_days > 0:
            event_day = parse_date_value(event_date)
            window_start = (event_day - timedelta(days=unseen_days)).isoformat() if event_day else ""
            if any(window_start <= day < event_date for day in days):
                row["_kind"] = "reopened"
                row["_demoted_from"] = "new"
                row["_minor"] = True
        elif kind == "gone" and rules.get("gone_requires_unlisted"):
            # その日以降の公式スナップショットに載っていれば、公式ページからは消えていない。
            still_listed = any(day >= event_date for day in days)
            if still_listed:
                row["_kind"] = "ended"
                row["_demoted_from"] = "gone"
                row["_minor"] = True
        adjusted.append(row)
    return adjusted


def change_kind(value: Any) -> str:
    """会社ごとに書き方の違う変化の種別を new/gone/ended/reopened にそろえる。"""
    text = str(value or "")
    if "新規" in text or text == "new":
        return "new"
    if "消失" in text or text == "gone":
        return "gone"
    if text.endswith("配布終了"):
        return "ended"
    if "再開" in text or text.endswith("配布中"):
        return "reopened"
    return "other"


def annotate_change_log(change_log: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """変化1件ごとに、同じクーポンの前後の出入りを書き添える。

    - _reappeared: 以前にも記録がある（初登場ではない）
    - _flaps: その日までの30日間に記録された出入りの回数
    - _came_back: 消えた・終了した後に、また出てきた
    記録ファイルは古い順に追記されるため、同じ日付の中は元の順番を保つ。
    """
    ordered = sorted(enumerate(change_log), key=lambda pair: (pair[1].get("date", ""), pair[0]))
    history: dict[str, list[tuple[int, str, str]]] = {}
    for position, (_, item) in enumerate(ordered):
        history.setdefault(str(item.get("id", "")), []).append(
            (position, str(item.get("date", "")), change_kind(item.get("type")))
        )
    annotated = []
    for position, (_, item) in enumerate(ordered):
        events = history.get(str(item.get("id", "")), [])
        date = str(item.get("date", ""))
        event_date = parse_date_value(date)
        window_start = (event_date - timedelta(days=30)).isoformat() if event_date else ""
        kind = change_kind(item.get("type"))
        annotated.append({
            **item,
            "_kind": kind,
            "_reappeared": any(pos < position for pos, _, _ in events),
            "_flaps": sum(1 for _, event_day, _ in events if window_start < event_day <= date),
            "_came_back": kind in {"gone", "ended"} and any(
                pos > position and later in {"new", "reopened"} for pos, _, later in events
            ),
        })
    return annotated


def format_log_rows(change_log: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for item in sorted(annotate_change_log(change_log), key=lambda row: row.get("date", ""), reverse=True):
        rows.append({
            "日付": item.get("date", ""),
            "種別": item.get("type", ""),
            "カテゴリ": item.get("category", ""),
            "ID": item.get("id", ""),
            "タイトル": item.get("title", ""),
            "エリア/割引": item.get("discount", item.get("area", "")),
            "_kind": item["_kind"],
            "_reappeared": item["_reappeared"],
            "_flaps": item["_flaps"],
            "_came_back": item["_came_back"],
            "_minor": False,
        })
    return rows


def parse_date_value(value: str | None) -> Any:
    if not value:
        return None
    match = re.search(r"\d{4}-\d{2}-\d{2}", value)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(0), "%Y-%m-%d").date()
    except ValueError:
        return None


def latest_available_data_date(providers: list[dict[str, Any]]) -> Any:
    dates = []
    for provider in providers:
        latest_file_date = parse_date_value(provider.get("latest_file"))
        if latest_file_date:
            dates.append(latest_file_date)
        for row in provider.get("logs", []):
            log_date = parse_date_value(row.get("日付"))
            if log_date:
                dates.append(log_date)
    return max(dates) if dates else None


def build_recent_day_filters(reference_date: Any = None) -> list[dict[str, str]]:
    today = datetime.now(JST).date()
    base_date = reference_date or today
    stale_labels = {
        0: "最新日",
        1: "1日前",
        2: "2日前",
        3: "3日前",
        4: "4日前",
        5: "5日前",
        6: "6日前",
    }
    filters = []
    for key, label, offset in RECENT_DAY_FILTERS:
        if base_date != today:
            label = stale_labels.get(offset, label)
        filters.append({
            "key": key,
            "label": label,
            "date": (base_date - timedelta(days=offset)).isoformat(),
        })
    return filters


def attach_recent_logs(providers: list[dict[str, Any]], day_filters: list[dict[str, str]]) -> list[dict[str, str]]:
    label_by_date = {item["date"]: item["label"] for item in day_filters}
    all_rows: list[dict[str, str]] = []

    for provider in providers:
        recent_rows: list[dict[str, str]] = []
        for row in provider.get("logs", []):
            date = row.get("日付", "")
            label = label_by_date.get(date)
            if not label:
                continue
            recent_row = {
                "対象日": label,
                "会社": provider["label"],
                **row,
            }
            recent_rows.append(recent_row)
            if not row.get("_minor"):
                all_rows.append(recent_row)
        provider["recent_logs"] = recent_rows

    return sorted(all_rows, key=lambda row: (row.get("日付", ""), row.get("会社", "")), reverse=True)


def next_action(provider: dict[str, Any], rows: list[dict[str, str]]) -> str:
    if provider.get("next_action"):
        return str(provider["next_action"])
    status = provider.get("coverage_status", "")
    if status == "auto_daily":
        return "日次監視を継続。差分が出たら記事更新候補へ回す。"
    if status == "official_codex":
        return "公式ページ差分をCodex定期監査へ送り、高確度差分だけレビュー下書きへ回す。"
    if status == "official_on_demand":
        return "必要なときだけ「深掘り」を実行し、公式ページの変更をCodex監査へ送る。"
    if status == "external_daily":
        return "Macの朝の収集が公式で確かめたきっぷを毎朝取り込む。終わる日を過ぎた行は配布終了にする。"
    if status == "auto_on_demand":
        return "必要なときだけ手動チェックを実行する。自動スクレイパーはそのまま使える。"
    if status == "master_import" and rows:
        return "公式取得スクレイパー化の候補。まず暫定データを目視確認。"
    if status == "article_exists" and rows:
        return "記事抽出データを目視確認し、公式取得元を決める。"
    if status == "article_exists":
        return "記事本文から現行クーポン枠を抽出し、取得元を決める。"
    if status == "manual_queue":
        return "公式/ASP/手入力の確認表を作る。"
    return "取得可否の初回調査が必要。"


def scoped_count_labels(provider: dict[str, Any], count_label: str) -> tuple[str, str, str]:
    """総数と誤認しない表示用ラベルを返す。"""
    scope_label = str(provider.get("count_scope_label") or "")
    short_label = str(provider.get("count_scope_short_label") or scope_label)
    if not scope_label:
        return count_label, count_label, "全"
    return f"{scope_label} {count_label}", f"{short_label}{count_label}", scope_label


def dashboard_manual_sources(provider: dict[str, Any]) -> list[dict[str, str]]:
    sources: list[dict[str, str]] = []
    for source in provider.get("manual_sources") or []:
        access_mode = str(source.get("access_mode") or "manual")
        sources.append(
            {
                "url": str(source.get("url") or ""),
                "purpose": str(source.get("purpose") or "確認対象ページ"),
                "access_mode": access_mode,
                "access_label": MANUAL_ACCESS_LABELS.get(access_mode, "手動確認待ち"),
                "reason": str(source.get("reason") or "自動取得対象外"),
            }
        )
    return sources


def load_hints(provider_id: str) -> dict[str, Any]:
    """Grok検索の最新の候補ファイル（未確認情報）を読む。"""
    path = latest_hints_file(provider_id)
    if not path:
        return {}
    try:
        return load_json(path)
    except (OSError, json.JSONDecodeError):
        return {}


def hint_template_json(provider: dict[str, Any], candidate: dict[str, Any]) -> str:
    """公式ドメイン上のURLが取れた候補を official_sources へ足すための雛形。"""
    if not candidate.get("official_domain_match") or not candidate.get("official_url"):
        return ""
    return json.dumps(
        {
            "url": candidate["official_url"],
            "fetch_method": "auto",
            "purpose": str(candidate.get("title") or "")[:40],
        },
        ensure_ascii=False,
    )


def format_hint_rows(provider: dict[str, Any], hints: dict[str, Any]) -> list[dict[str, str]]:
    rows = []
    for candidate in hints.get("candidates") or []:
        rows.append(
            {
                "会社": provider["label"],
                "状態": HINT_STATUS_LABELS.get(candidate.get("status", ""), candidate.get("status", "")),
                "題名": str(candidate.get("title") or ""),
                "種別": HINT_KIND_LABELS.get(candidate.get("kind", ""), candidate.get("kind", "")),
                "確度": HINT_CONFIDENCE_LABELS.get(candidate.get("confidence", ""), candidate.get("confidence", "")),
                "見つけた場所": str(candidate.get("found_url") or ""),
                "公式URL": str(candidate.get("official_url") or ""),
                "根拠": str(candidate.get("evidence") or ""),
                "割引・コード": str(candidate.get("discount") or ""),
                "期間": str(candidate.get("period") or ""),
                "観測日": str(candidate.get("observed_date") or ""),
                "登録用の雛形": hint_template_json(provider, candidate),
            }
        )
    return rows


def previous_page_table(provider_id: str, path: Path | None = None) -> list[dict[str, Any]]:
    """前回のダッシュボードの行から、掲載ページの表を組み直す（1回分だけ引き継ぐ）。

    Secrets を戻さずに作り直したとき（手元の監査など）に、リンク列が消えないようにする。
    引き継げるのは、前回が Secrets の表で作られたときだけ。引き継ぎの引き継ぎはしない。
    使うのは公開済みのダッシュボードにある値だけ。
    """
    path = path or PREVIOUS_DASHBOARD
    try:
        data = load_json(path)
    except (OSError, ValueError):
        return []
    providers = data.get("providers", []) if isinstance(data, dict) else []
    previous = next((item for item in providers if isinstance(item, dict) and item.get("id") == provider_id), None)
    if not previous or previous.get("page_link_table_source") != "secrets":
        return []
    table: dict[str, dict[str, Any]] = {}
    for row in list(previous.get("rows") or []) + list(previous.get("extra_page_rows") or []):
        if not isinstance(row, dict):
            continue
        key = normalize_page_url(row.get("詳細URL"))
        links = {site: str(row.get(column) or "") for site, column in PAGE_LINK_COLUMNS.items()}
        if not key or key in table or not (row.get(PAGE_NAME_COLUMN) or any(links.values())):
            continue
        table[key] = {
            "page_url": row.get("詳細URL", ""),
            "page_key": key,
            "page_name": str(row.get(PAGE_NAME_COLUMN) or ""),
            "links": links,
        }
    return list(table.values())


def resolve_page_table(provider_id: str, affiliate_config: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    table = page_link_table(affiliate_config)
    if table:
        return table, "secrets"
    carried = previous_page_table(provider_id)
    if carried:
        return carried, "previous_dashboard"
    return [], "none"


def load_extra_page_rows(
    provider: dict[str, Any],
    affiliate_config: dict[str, Any],
    page_table: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """クーポン一覧の外のページ（中四国LINEなど）の券を、同じ列の形で返す。"""
    if provider.get("id") not in EXTRA_PAGE_PROVIDERS:
        return [], []
    from his_extra_pages import EXTRA_PAGES_FILE, load_extra_coupons

    if not provider.get("data_dir"):
        return [], []
    coupons, pages = load_extra_coupons(ROOT / provider["data_dir"] / EXTRA_PAGES_FILE.name)
    rows = [format_coupon_row(coupon, provider, "extra_page", affiliate_config, page_table) for coupon in coupons]
    return rows, pages


def page_link_summary(rows: list[dict[str, Any]]) -> tuple[int, list[dict[str, Any]]]:
    """配布終了を除いた未設定の件数と、掲載ページごとのまとめ。"""
    unset = 0
    pages: dict[str, dict[str, Any]] = {}
    for row in rows:
        status = row.get(PAGE_STATUS_COLUMN, "")
        if row.get("配布状況") != "配布終了" and status != PAGE_STATUS_SET:
            unset += 1
        key = normalize_page_url(row.get("詳細URL")) or "（掲載ページ不明）"
        page = pages.setdefault(
            key,
            {
                "page_url": row.get("詳細URL", ""),
                "page_name": row.get(PAGE_NAME_COLUMN, ""),
                "status": status,
                "count": 0,
                "active_count": 0,
                "links": {site: row.get(column, "") for site, column in PAGE_LINK_COLUMNS.items()},
            },
        )
        page["count"] += 1
        if row.get("配布状況") != "配布終了":
            page["active_count"] += 1
    ordered = sorted(pages.values(), key=lambda item: (item["status"] == PAGE_STATUS_SET, -item["count"]))
    return unset, ordered


def build_provider_payload(
    provider: dict[str, Any], pending_audit_counts: dict[str, int] | None = None
) -> dict[str, Any]:
    coupons, latest_file, file_kind = load_latest_data(provider.get("data_dir"))
    legacy_used = False
    if not coupons and provider.get("legacy_data_dir"):
        coupons, latest_file, file_kind = load_latest_data(provider.get("legacy_data_dir"))
        legacy_used = bool(coupons)
    affiliate_config = load_affiliate_config(provider["id"])
    page_mode = uses_page_links(provider["id"])
    page_table, page_table_source = (
        resolve_page_table(provider["id"], affiliate_config) if page_mode else ([], "")
    )
    rows = [
        format_coupon_row(coupon, provider, file_kind, affiliate_config, page_table if page_mode else None)
        for coupon in coupons
    ]
    extra_rows, extra_pages = (
        load_extra_page_rows(provider, affiliate_config, page_table) if page_mode else ([], [])
    )
    page_unset_count, page_link_pages = page_link_summary(rows + extra_rows) if page_mode else (0, [])
    log_rows = apply_change_rules(
        format_log_rows(load_change_log(provider.get("data_dir"))),
        provider_change_rules(provider),
        load_official_listing_dates(provider.get("data_dir")),
    )
    on_demand = is_on_demand(provider)
    jp_only = provider.get("fetch_location") == "jp_mac"
    external = is_external_collected(provider)
    monitor_mode = "指定時" if on_demand else ("常時（Mac）" if jp_only or external else "常時")
    pending_audits = (pending_audit_counts or {}).get(provider["id"], 0)
    affiliate_status = affiliate_setup_status(provider["id"])
    if page_mode:
        source_note = {
            "secrets": "",
            "previous_dashboard": "・前回のダッシュボードから引き継ぎ",
            "none": "",
        }.get(page_table_source, "")
        table_label = f"掲載ページの表 {len(page_table)}ページ{source_note}" if page_table else "掲載ページの表なし"
        affiliate_status = f"{table_label}（リンク未設定 {page_unset_count}件）"
    hints = load_hints(provider["id"])
    hint_rows = format_hint_rows(provider, hints)
    active = sum(1 for row in rows if row["配布状況"] == "配布中")
    ended = sum(1 for row in rows if row["配布状況"] == "配布終了")
    review = sum(1 for row in rows if row["配布状況"] not in {"配布中", "配布終了"})
    coverage = provider.get("coverage_status", "")
    frequency, frequency_label = provider_frequency(provider)
    check_status = load_provider_check(provider["id"])
    official_state = load_official_state(provider["id"])
    count_status, count_label, count_detail, audit_label = official_audit_display(
        coverage,
        rows,
        coupons,
        check_status,
        official_state,
    )
    count_display_label, tab_count_label, count_noun = scoped_count_labels(
        provider, count_label
    )
    count_scope_detail = str(provider.get("count_scope_detail") or "")
    if count_scope_detail:
        count_detail = f"{count_detail}。{count_scope_detail}"
    manual_sources = dashboard_manual_sources(provider)
    visual_summary = load_visual_summary(provider.get("data_dir"))
    region_filters = [
        {"code": item.get("code", ""), "label": item.get("label", "")}
        for item in visual_summary.get("regions", [])
        if item.get("code") and item.get("label")
    ]
    source_label = "未整備"
    if rows:
        if coverage == "auto_daily":
            source_label = "日次JSON"
        elif coverage == "official_codex":
            source_label = "公式ページ＋Codex監査JSON"
            if provider.get("coverage_scope") == "curated_representative":
                source_label += "（代表）"
        elif coverage == "master_import":
            source_label = "coupon-master暫定JSON"
        elif coverage == "article_exists":
            source_label = "記事抽出暫定JSON"
        elif coverage in {"official_on_demand", "auto_on_demand"}:
            source_label = "公式取得JSON（指定時）"
        elif coverage == "external_daily":
            source_label = "朝の収集JSON（公式で5項目を確認）"
        else:
            source_label = "暫定JSON"
    elif coverage == "official_codex":
        source_label = {
            "held": "公式ページ＋Codex監査保留",
            "pending": "公式ページ＋Codex監査待ち",
        }.get(count_status, "公式ページ＋Codex監査済み")
        if provider.get("coverage_scope") == "curated_representative":
            source_label += "（代表）"
    elif provider.get("article_paths"):
        source_label = "記事HTMLあり"

    check_date = parse_date_value(check_status.get("data_date"))
    file_date = parse_date_value(latest_file)
    data_date = check_status.get("data_date") or (file_date.isoformat() if file_date else "")
    freshness = check_status.get("freshness_status") or ""
    if file_date and not legacy_used and (check_date is None or file_date > check_date):
        # 監査の反映などで、GitHub Actions の前回記録より新しいファイルができている。
        # 次の取得を待たずに、そのファイルの日付で鮮度を計り直す。
        data_date = file_date.isoformat()
        freshness = ""
    freshness = freshness or infer_freshness(
        data_date,
        check_status.get("check_type", ""),
        int(provider.get("freshness_sla_hours", 30)),
    )
    unchanged_confirmed_at = unchanged_page_confirmed_at(
        check_status, data_date, pending_audits, legacy_used
    )
    display_freshness = freshness_label(freshness)
    if unchanged_confirmed_at:
        # 最新の取得でページが反映済みの内容のままなら、確定データの日付ではなく
        # 変化なしを確かめた取得日で鮮度を計る。取得が止まれば期限超過へ戻る。
        confirmed_date = parse_date_value(unchanged_confirmed_at)
        freshness = infer_freshness(
            confirmed_date.isoformat(),
            check_status.get("check_type", ""),
            int(provider.get("freshness_sla_hours", 30)),
        )
        display_freshness = (
            f"{freshness_label(freshness)}"
            f"（{confirmed_date.month}/{confirmed_date.day} 変化なしを確認）"
        )
    if legacy_used:
        source_label = "記事抽出暫定JSON（深掘り前の旧データ）"
    if coverage == "official_on_demand":
        if pending_audits:
            audit_label = "監査待ち"
        elif official_state.get("last_audit_status") == "held":
            audit_label = "監査保留"
        elif any(coupon.get("source_type") == "official_codex_audit" for coupon in coupons):
            audit_label = "監査済み"
        else:
            audit_label = "未実施"
    official_fetched_at = check_status.get("official_fetched_at", "")
    # 最後に取得した中身の判定が済んでいれば（変化なしの判定を含む）、その取得の時刻で確かめたと言える。
    # 判定の結果が「変化なし」の回は券のファイルが新しくならないので、データの日付だけでは古く見える。
    judged_hash = str(official_state.get("processed_hash") or "")
    official_judged_at = (
        official_fetched_at
        if official_fetched_at
        and official_state.get("last_audit_status") == "processed"
        and judged_hash
        and judged_hash == str(official_state.get("observed_hash") or "")
        else ""
    )
    url_checked_at = check_status.get("url_checked_at", "")
    deep_dive_at = check_status.get("deep_dive_at", "") if check_status.get("deep_dive") else ""
    if not deep_dive_at and on_demand and check_status.get("check_type") in {
        "official_monitor",
        "official_page_candidate",
    }:
        deep_dive_at = official_fetched_at
    return {
        "id": provider["id"],
        "label": provider["label"],
        "site_targets": provider.get("site_targets", []),
        "classification": provider.get("classification", ""),
        "coverage_status": coverage,
        "coverage_label": COVERAGE_LABELS.get(coverage, coverage),
        "check_frequency": frequency,
        "check_frequency_label": frequency_label,
        "freshness_sla_hours": int(provider.get("freshness_sla_hours", 30)),
        "manual_action_url": WORKFLOW_URL,
        "manual_gh_command": (
            kippu_import_command()
            if external
            else local_deep_command(provider["id"])
            if jp_only
            else manual_gh_command(provider["id"], deep=on_demand)
        ),
        "local_deep_command": kippu_import_command() if external else local_deep_command(provider["id"]),
        "on_demand": on_demand,
        "jp_only": jp_only,
        "monitor_mode": monitor_mode,
        "deep_dive_at": deep_dive_at,
        "pending_audit_count": pending_audits,
        "asp_setup_status": affiliate_status,
        "page_link_mode": page_mode,
        "page_link_sites": (
            [{"key": site, "label": label, "column": PAGE_LINK_COLUMNS[site]} for site, label in PAGE_LINK_SITES]
            if page_mode
            else []
        ),
        "page_link_table_source": page_table_source,
        "page_link_table_count": len(page_table),
        "page_link_unset_count": page_unset_count,
        "page_link_pages": page_link_pages,
        "extra_page_rows": extra_rows,
        "extra_pages": extra_pages,
        "legacy_used": legacy_used,
        "hints": hints,
        "hint_rows": hint_rows,
        "hint_new_count": sum(1 for row in hint_rows if row["状態"] == HINT_STATUS_LABELS["new"]),
        "hint_generated_at": hints.get("generated_at", ""),
        "hint_status": hints.get("status", ""),
        "hint_error": hints.get("error", ""),
        "check_status": check_status,
        "visual_summary": visual_summary,
        "region_filters": region_filters,
        "data_date": data_date,
        "freshness_status": freshness,
        "freshness_label": display_freshness,
        "unchanged_confirmed_at": unchanged_confirmed_at,
        "official_fetched_at": official_fetched_at,
        "official_judged_at": official_judged_at,
        "url_checked_at": url_checked_at,
        "ai_label": audit_label,
        "count_status": count_status,
        "count_label": count_label,
        "count_display_label": count_display_label,
        "tab_count_label": tab_count_label,
        "count_noun": count_noun,
        "count_detail": count_detail,
        "coverage_scope": provider.get("coverage_scope", ""),
        "count_scope_detail": count_scope_detail,
        "manual_sources": manual_sources,
        "manual_source_count": len(manual_sources),
        "note": provider.get("note", ""),
        "latest_file": latest_file,
        "source_label": source_label,
        "article_count": len(provider.get("article_paths", [])),
        "rows": rows,
        "article_category_sources": (
            load_json(ROOT / "jtb_coupon_data" / "article_category_sources_latest.json")
            if provider["id"] == "jtb" and (ROOT / "jtb_coupon_data" / "article_category_sources_latest.json").exists()
            else []
        ),
        "logs": log_rows,
        "summary": {
            "会社": provider["label"],
            "監視区分": monitor_mode,
            "対象サイト": " / ".join(provider.get("site_targets", [])),
            "分類": provider.get("classification", ""),
            "監視頻度": frequency_label,
            "取得状態": COVERAGE_LABELS.get(coverage, coverage),
            "件数": count_display_label,
            "配布中": str(active) if count_status == "confirmed" else "—",
            "配布終了": str(ended) if count_status == "confirmed" else "—",
            "要確認": str(review) if count_status == "confirmed" else "—",
            "公式画面表示": (
                str(visual_summary["visible_count"])
                if visual_summary.get("visible_count") is not None
                else "未確認"
            ),
            "HTML内非表示": (
                str(visual_summary["hidden_dom_count"])
                if visual_summary.get("hidden_dom_count") is not None
                else "未確認"
            ),
            "画面確認日時": visual_summary.get("official_checked_at") or "なし",
            "公式取得日時": official_fetched_at or "なし",
            "最終深掘り日": (deep_dive_at or "未実施") if on_demand else "-",
            "URL確認日時": url_checked_at or "なし",
            "データ日": data_date or "不明",
            "鮮度": display_freshness,
            "Codex監査": audit_label,
            "監査待ち": str(pending_audits) if pending_audits else "0",
            "最新データ": latest_file or "なし",
            "データ元": source_label,
            "ASP設定": affiliate_status,
            "次アクション": next_action(provider, rows),
        },
    }


FLASH_EVENT_FIELDS = ["詳細URL", "割引額", "予約期間", "出発/宿泊期間", "配布状況", "残り枚数", "種別", "カテゴリ", "予約対象地域", "表示地域"]
CAMPAIGN_HINT_KINDS = {"セール", "キャンペーン", "ポイント", "会員特典"}
CAMPAIGN_STALE_DAYS = 14


def period_is_over(period: str, today: Any) -> bool:
    """期間の文に書かれた年付きの日付が、すべて今日より前なら終わったとみなす。"""
    dates = []
    for year, month, day in re.findall(r"(\d{4})[年/.-](\d{1,2})[月/.-](\d{1,2})", period or ""):
        try:
            dates.append(datetime(int(year), int(month), int(day)).date())
        except ValueError:
            continue
    return bool(dates) and max(dates) < today


def campaign_item_is_over(item: dict[str, Any], today: Any) -> bool:
    """キャンペーン欄の行が終わったかを決める。

    予約（販売）期間に年つきの日付があれば、それだけで決める。航空券のセールのように
    「販売は終わったが搭乗期間は先」の行を、開催中として残さないため。
    予約期間が無い行は、今までどおり period に書かれた日付すべてで決める。
    """
    booking = str(item.get("booking_period", "") or "")
    if re.search(r"\d{4}[年/.-]\d{1,2}[月/.-]\d{1,2}", booking):
        return period_is_over(booking, today)
    return period_is_over(str(item.get("period", "") or ""), today)


REP_PAGE_FIELDS = ("kind", "title", "discount", "period", "url", "evidence")


def load_rep_page_campaigns(registry_provider: dict[str, Any], provider: dict[str, Any]) -> list[dict[str, Any]]:
    """本人が開いた代表ページ（セールの日程・航空券付きパックの券など）を、キャンペーン欄の行にする。

    置き場は <data_dir>/rep_pages.json。無い会社・読めない会社は何も足さない。
    クーポンの行（rows）には入れないので、件数・速報・記事の照合には影響しない。
    """
    data_dir = registry_provider.get("data_dir")
    path = ROOT / data_dir / "rep_pages.json" if data_dir else None
    if not path or not path.exists():
        return []
    try:
        payload = load_json(path)
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(payload, dict):
        return []
    as_of = str(payload.get("as_of", ""))
    items = []
    for raw in payload.get("items") or []:
        if not isinstance(raw, dict) or not raw.get("title"):
            continue
        item = {field: str(raw.get(field, "") or "") for field in REP_PAGE_FIELDS}
        item.update({
            "provider_id": provider["id"],
            "provider": provider["label"],
            "source": "official",
            "as_of": as_of,
        })
        items.append(item)
    return items


def load_recent_snapshot_rows(
    registry_provider: dict[str, Any], provider: dict[str, Any], since: Any
) -> dict[str, dict[str, Any]]:
    """直近の日次ファイルから、ID→表示用の行を作る（消えたクーポンの詳細を引くため）。"""
    data_dir = registry_provider.get("data_dir")
    if not data_dir or not (ROOT / data_dir).exists():
        return {}
    affiliate_config = load_affiliate_config(provider["id"])
    index: dict[str, dict[str, Any]] = {}
    for path in sorted((ROOT / data_dir).glob("coupons_*.json")):
        file_date = parse_date_value(path.name)
        if since and file_date and file_date < since:
            continue
        try:
            coupons = load_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        for coupon in coupons if isinstance(coupons, list) else []:
            row = format_coupon_row(coupon, registry_provider, "coupons", affiliate_config)
            if row.get("ID"):
                index[row["ID"]] = row
    return index


def freshness_chip(provider: dict[str, Any], latest_date: Any) -> dict[str, Any]:
    """常時監視の会社について、情報がいつ時点のものかを1行で表す。"""
    data_date = parse_date_value(provider.get("data_date"))
    fetched = provider.get("official_fetched_at") or provider.get("check_status", {}).get("completed_at", "")
    fetched_date = parse_date_value(fetched)
    pending = provider.get("pending_audit_count") or 0
    confirmed_at = provider.get("unchanged_confirmed_at") or ""
    confirmed_date = parse_date_value(confirmed_at)
    if data_date and confirmed_date:
        # ページは前回の監査から変わっていない。内容の日付と確かめた日時を並べる。
        state = "fresh" if latest_date and confirmed_date >= latest_date else "stale"
        text = f"{data_date.month}/{data_date.day} の内容・{confirmed_date.month}/{confirmed_date.day}"
        time_match = re.search(r"T(\d{2}:\d{2})", confirmed_at)
        if time_match:
            text += f" {time_match.group(1)}"
        text += " に変化なしを確認"
    elif data_date and latest_date and data_date >= latest_date:
        state, text = "fresh", f"{data_date.month}/{data_date.day} 取得"
        time_match = re.search(r"T(\d{2}:\d{2})", str(fetched))
        if time_match and fetched_date == data_date:
            text = f"{data_date.month}/{data_date.day} {time_match.group(1)} 取得"
    elif data_date:
        state = "stale"
        text = f"{data_date.month}/{data_date.day} の情報のまま"
        if fetched_date and fetched_date > data_date and pending:
            text += f"（公式ページは取得済み・読み取り待ち {pending} 件）"
    else:
        state, text = "unknown", "取得なし"
    return {"id": provider["id"], "label": provider["label"], "state": state, "text": text}


def build_flash_data(
    providers: list[dict[str, Any]],
    registry: list[dict[str, Any]],
    day_filters: list[dict[str, str]],
) -> dict[str, Any]:
    """速報タブ（その日に出た・消えたクーポン）とキャンペーン欄のデータを作る。"""
    registry_by_id = {item["id"]: item for item in registry}
    oldest = parse_date_value(day_filters[-1]["date"]) if day_filters else None
    since = oldest - timedelta(days=2) if oldest else None
    latest_date = parse_date_value(day_filters[0]["date"]) if day_filters else None

    events: list[dict[str, Any]] = []
    for provider in providers:
        recent = provider.get("recent_logs") or []
        if not recent:
            continue
        current = {row["ID"]: row for row in provider.get("rows", []) if row.get("ID")}
        snapshots = load_recent_snapshot_rows(registry_by_id.get(provider["id"], {}), provider, since)
        for log in recent:
            coupon_id = log.get("ID", "")
            source = current.get(coupon_id) or snapshots.get(coupon_id) or {}
            event = {
                "day": log.get("対象日", ""),
                "date": log.get("日付", ""),
                "provider_id": provider["id"],
                "provider": provider["label"],
                "kind": log.get("_kind", "other"),
                "type": log.get("種別", ""),
                "id": coupon_id,
                "title": log.get("タイトル", "") or source.get("タイトル", ""),
                "discount": log.get("エリア/割引", "") or source.get("割引額", ""),
                "reappeared": bool(log.get("_reappeared")),
                "flaps": int(log.get("_flaps") or 0),
                "came_back": bool(log.get("_came_back")),
                "still_listed": coupon_id in current,
                "demoted_from": log.get("_demoted_from", ""),
            }
            for field in FLASH_EVENT_FIELDS:
                event[field] = source.get(field, "")
            if not event["カテゴリ"]:
                event["カテゴリ"] = log.get("カテゴリ", "")
            reg = extract_regions(
                booking_regions=event.get("予約対象地域", ""),
                title=event["title"],
                category=event["カテゴリ"],
                conditions=source.get("条件", ""),
                display_area=event.get("表示地域", ""),
            )
            event["region"] = reg["region"]
            event["areas"] = reg["areas"]
            event["region_terms"] = reg["region_terms"]
            events.append(event)

    today = datetime.now(JST).date()
    campaigns: list[dict[str, Any]] = []
    for provider in providers:
        for row in provider.get("rows", []):
            if row.get("種別", "クーポン") == "クーポン" or row.get("配布状況") == "配布終了":
                continue
            campaigns.append({
                "provider_id": provider["id"],
                "provider": provider["label"],
                "source": "official",
                "kind": row.get("種別", ""),
                "title": row.get("タイトル", ""),
                "discount": row.get("割引額", ""),
                "period": " ／ ".join(v for v in [row.get("予約期間", ""), row.get("出発/宿泊期間", "")] if v),
                "booking_period": row.get("予約期間", ""),
                "url": row.get("詳細URL", ""),
                "evidence": row.get("条件", ""),
                "as_of": provider.get("data_date", ""),
            })
        campaigns.extend(load_rep_page_campaigns(registry_by_id.get(provider["id"], {}), provider))
        for hint in provider.get("hint_rows", []):
            if hint.get("種別") not in CAMPAIGN_HINT_KINDS:
                continue
            campaigns.append({
                "provider_id": provider["id"],
                "provider": provider["label"],
                "source": "hint",
                "kind": hint.get("種別", ""),
                "title": hint.get("題名", ""),
                "discount": hint.get("割引・コード", ""),
                "period": hint.get("期間", ""),
                "url": hint.get("公式URL", "") or hint.get("見つけた場所", ""),
                "evidence": hint.get("根拠", ""),
                "as_of": hint.get("観測日", ""),
                "hint_status": hint.get("状態", ""),
            })
    campaigns = [item for item in campaigns if not campaign_item_is_over(item, today)]
    for item in campaigns:
        as_of = parse_date_value(item["as_of"])
        item["stale"] = bool(as_of and (today - as_of).days > CAMPAIGN_STALE_DAYS)

    hint_news = []
    for provider in providers:
        for hint in provider.get("hint_rows", []):
            if hint.get("状態") != HINT_STATUS_LABELS["new"]:
                continue
            reg = extract_regions(
                title=hint.get("題名", ""),
                evidence=hint.get("根拠", ""),
            )
            hint_news.append({
                "provider_id": provider["id"],
                "provider": provider["label"],
                "kind": hint.get("種別", ""),
                "title": hint.get("題名", ""),
                "discount": hint.get("割引・コード", ""),
                "period": hint.get("期間", ""),
                "url": hint.get("公式URL", "") or hint.get("見つけた場所", ""),
                "date": hint.get("観測日", ""),
                "region": reg["region"],
                "areas": reg["areas"],
                "region_terms": reg["region_terms"],
            })

    return {
        "freshness": [freshness_chip(provider, latest_date) for provider in providers if not provider.get("on_demand")],
        "events": events,
        "campaigns": campaigns,
        "hint_news": hint_news,
        "area_catalog": AREA_CATALOG,
    }


def build_dashboard_data() -> dict[str, Any]:
    pending_audit_counts = load_pending_audit_counts()
    registry = load_registry()
    providers = [build_provider_payload(provider, pending_audit_counts) for provider in registry]
    hint_rows = [row for provider in providers for row in provider["hint_rows"]]
    hint_run = {}
    run_path = HINTS_ROOT / "run-latest.json"
    if run_path.exists():
        try:
            hint_run = load_json(run_path)
        except (OSError, json.JSONDecodeError):
            hint_run = {}
    recent_day_filters = build_recent_day_filters(latest_available_data_date(providers))
    recent_change_rows = attach_recent_logs(providers, recent_day_filters)
    return {
        "schema_version": DASHBOARD_SCHEMA_VERSION,
        "generated_at": datetime.now(JST).strftime("%Y-%m-%d %H:%M JST"),
        "providers": providers,
        "summary_rows": [provider["summary"] for provider in providers],
        "hint_rows": hint_rows,
        "hint_run": hint_run,
        "recent_change_dates": recent_day_filters,
        "recent_change_rows": recent_change_rows,
        "deals": build_catalog(ROOT, providers),
        "article_watch": load_article_watch(ROOT),
        "coupon_articles": (load_json(ROOT / "editorial_data/coupon-articles.json")
                            if (ROOT / "editorial_data/coupon-articles.json").exists() else {"sites": []}),
        "flash": build_flash_data(providers, registry, recent_day_filters),
        "columns": {
            "summary": SUMMARY_COLUMNS,
            "coupons": COMMON_COLUMNS,
            "logs": LOG_COLUMNS,
            "recent_logs": RECENT_LOG_COLUMNS,
            "hints": HINT_COLUMNS,
        },
    }


def generate_html(data: dict[str, Any]) -> str:
    data_json = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>旅行会社のクーポン・セール・お得情報</title>
<link href="https://unpkg.com/gridjs@6.2.0/dist/theme/mermaid.min.css" rel="stylesheet" />
<style>
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #f6f7f9; color: #24313f; }}
.header {{ background: #172033; color: #fff; padding: 20px 24px; }}
.header h1 {{ font-size: 1.35rem; font-weight: 700; letter-spacing: 0; }}
.header .updated {{ font-size: 0.85rem; opacity: 0.78; margin-top: 5px; }}
.header .doc-links {{ font-size: 0.82rem; margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px 14px; opacity: 0.92; }}
.header .doc-links a {{ color: #cfe3ff; text-decoration: underline; }}
.header .doc-links a:hover {{ color: #fff; }}
.tabs {{ display: flex; flex-wrap: wrap; gap: 4px; background: #fff; border-bottom: 1px solid #dfe4ea; padding: 8px 12px 0; position: sticky; top: 0; z-index: 100; }}
.tab {{ padding: 10px 12px; cursor: pointer; border: 1px solid transparent; border-bottom: 3px solid transparent; background: none; color: #516071; font-size: 0.86rem; line-height: 1.2; }}
.tab:hover {{ background: #f4f7fb; color: #202b38; }}
.tab.active {{ color: #0f5caa; border-bottom-color: #0f5caa; font-weight: 700; }}
.tab-count {{ color: #738092; font-size: 0.75rem; margin-left: 3px; }}
.tab-content {{ display: none; padding: 20px 24px; }}
.tab-content.active {{ display: block; }}
.section {{ margin-bottom: 26px; }}
.section h2 {{ font-size: 1.08rem; margin-bottom: 12px; padding-left: 10px; border-left: 4px solid #0f5caa; }}
.note {{ background: #fff; border: 1px solid #dfe4ea; border-radius: 8px; padding: 12px; margin-bottom: 14px; color: #47566a; line-height: 1.6; font-size: 0.88rem; }}
.stats {{ display: flex; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }}
.stat {{ padding: 8px 12px; border-radius: 8px; font-size: 0.86rem; font-weight: 700; background: #fff; border: 1px solid #dfe4ea; }}
.stat.active {{ color: #146c43; background: #e9f7ef; border-color: #bde5cf; }}
.stat.ended {{ color: #a52834; background: #fdecef; border-color: #f4c2ca; }}
.kind-badge {{ display: inline-block; white-space: nowrap; padding: 2px 8px; border-radius: 10px; font-size: 0.78rem; font-weight: 700; }}
.kind-coupon {{ color: #0f5caa; background: #e8f1fb; }}
.kind-campaign {{ color: #8a4b00; background: #fff1e0; }}
.deep-list {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 10px; }}
.deep-card {{ background: #fff; border: 1px solid #dfe4ea; border-radius: 8px; padding: 12px; font-size: 0.86rem; line-height: 1.6; }}
.deep-card .deep-name {{ font-weight: 700; margin-bottom: 4px; }}
.deep-card .deep-meta {{ color: #47566a; font-size: 0.8rem; }}
.deep-card .deep-actions {{ margin-top: 8px; display: flex; gap: 6px; flex-wrap: wrap; }}
.deep-card button {{ font-size: 0.78rem; padding: 5px 9px; border-radius: 6px; border: 1px solid #0f5caa; background: #fff; color: #0f5caa; cursor: pointer; }}
.deep-card button:hover {{ background: #e8f1fb; }}
.stat.review {{ color: #7a5200; background: #fff5d6; border-color: #f0d98b; }}
.page-link-table {{ border-collapse: collapse; width: 100%; margin: 6px 0 10px; font-size: 0.84rem; background: #fff; }}
.page-link-table th, .page-link-table td {{ border: 1px solid #dfe4ea; padding: 6px 8px; text-align: left; vertical-align: top; }}
.page-link-table th {{ background: #f4f6f8; white-space: nowrap; }}
.manual-panel {{ display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 12px; align-items: center; background: #fff; border: 1px solid #dfe4ea; border-radius: 8px; padding: 12px; margin-bottom: 14px; }}
.manual-title {{ font-weight: 700; font-size: 0.92rem; color: #24313f; margin-bottom: 5px; }}
.manual-meta {{ display: inline-block; color: #5c6978; font-size: 0.82rem; margin-right: 8px; line-height: 1.6; }}
.manual-hint {{ color: #667386; font-size: 0.8rem; line-height: 1.5; margin-top: 6px; }}
.manual-actions {{ display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }}
.manual-run-btn,.copy-gh-btn {{ border: 1px solid #0f5caa; border-radius: 6px; padding: 8px 12px; cursor: pointer; font-size: 0.83rem; font-weight: 700; }}
.manual-run-btn {{ background: #0f5caa; color: #fff; }}
.copy-gh-btn {{ background: #fff; color: #0f5caa; }}
.copy-gh-btn.copied {{ background: #146c43; border-color: #146c43; color: #fff; }}
.manual-command {{ grid-column: 1 / -1; display: block; background: #f4f6f8; border: 1px solid #dfe4ea; border-radius: 6px; padding: 8px 10px; color: #2c3b4c; font-size: 0.8rem; overflow-x: auto; white-space: nowrap; }}
.source-queue {{ margin-top: 9px; border-top: 1px solid #e3e8ef; padding-top: 8px; }}
.source-queue summary {{ cursor: pointer; color: #7a5200; font-size: 0.82rem; font-weight: 700; }}
.source-queue ul {{ margin: 8px 0 0 20px; }}
.source-queue li {{ margin: 5px 0; color: #566477; font-size: 0.8rem; line-height: 1.45; }}
.source-queue a {{ color: #0f5caa; }}
.check-pill {{ display: inline-block; border-radius: 999px; padding: 2px 8px; font-size: 0.78rem; font-weight: 700; margin-right: 8px; }}
.check-success {{ background: #e9f7ef; color: #146c43; }}
.check-unchanged,.check-snapshot_checked {{ background: #e9f7ef; color: #146c43; }}
.check-baseline {{ background: #eaf3ff; color: #0f5caa; }}
.check-warning {{ background: #fff5d6; color: #7a5200; }}
.check-audit_pending,.check-baseline_pending,.check-audit_held {{ background: #fff5d6; color: #7a5200; }}
.check-needs_review {{ background: #fff5d6; color: #7a5200; }}
.check-error {{ background: #fdecef; color: #a52834; }}
.check-no_data,.check-none {{ background: #eef2f7; color: #5c6978; }}
.toolbar {{ display: flex; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; align-items: center; }}
.filter-btn,.copy-btn,.col-toggle-btn {{ padding: 6px 12px; border: 1px solid #cbd5e1; border-radius: 6px; background: #fff; cursor: pointer; font-size: 0.83rem; color: #2c3b4c; }}
.region-filter-label {{ display: inline-flex; align-items: center; gap: 6px; color: #4c596a; font-size: 0.83rem; font-weight: 700; }}
.region-filter-select {{ padding: 6px 28px 6px 10px; border: 1px solid #0f5caa; border-radius: 6px; background: #fff; color: #0f5caa; font-size: 0.83rem; }}
.filter-btn.active {{ border-color: #0f5caa; background: #eaf3ff; color: #0f5caa; font-weight: 700; }}
.filter-btn.active-green {{ border-color: #16834f; background: #e9f7ef; color: #146c43; font-weight: 700; }}
.filter-btn.active-red {{ border-color: #b02a37; background: #fdecef; color: #a52834; font-weight: 700; }}
.filter-btn.active-yellow {{ border-color: #a66b00; background: #fff5d6; color: #7a5200; font-weight: 700; }}
.copy-btn {{ margin-left: auto; border-color: #0f5caa; background: #0f5caa; color: #fff; }}
.copy-btn.copied {{ background: #146c43; border-color: #146c43; }}
.col-panel {{ display: none; background: #fff; border: 1px solid #dfe4ea; border-radius: 8px; padding: 10px; margin-bottom: 12px; }}
.col-panel.open {{ display: flex; flex-wrap: wrap; gap: 6px; }}
.col-chip {{ padding: 4px 9px; border: 1px solid #cbd5e1; border-radius: 16px; background: #fff; cursor: pointer; font-size: 0.78rem; user-select: none; }}
.col-chip.on {{ border-color: #0f5caa; background: #eaf3ff; color: #0f5caa; }}
.col-chip.off {{ background: #f1f3f5; color: #9099a5; text-decoration: line-through; }}
.gridjs-td {{ font-size: 0.84rem; line-height: 1.5; max-width: 430px; white-space: normal; word-break: break-word; }}
.gridjs-th {{ white-space: nowrap; }}
.gridjs-wrapper {{ overflow-x: auto; }}
.gridjs-table {{ width: auto !important; min-width: 100%; }}
.status-active,.status-ended,.status-review {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.78rem; font-weight: 700; }}
.status-active {{ background: #e9f7ef; color: #146c43; }}
.status-ended {{ background: #fdecef; color: #a52834; }}
.status-review {{ background: #fff5d6; color: #7a5200; }}
.official-visible {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.78rem; font-weight: 700; background: #e9f7ef; color: #146c43; white-space: nowrap; }}
.evidence-link {{ display: inline-block; line-height: 0; }}
.evidence-thumb {{ width: 92px; height: 68px; object-fit: cover; object-position: top; border: 1px solid #cbd5e1; border-radius: 6px; background: #fff; }}
.evidence-thumb:hover {{ border-color: #0f5caa; box-shadow: 0 2px 8px rgba(15, 92, 170, 0.18); }}
.day-badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.78rem; font-weight: 700; background: #eef2f7; color: #4c596a; white-space: nowrap; }}
.day-badge.today {{ background: #e9f7ef; color: #146c43; }}
.day-badge.yesterday {{ background: #eaf3ff; color: #0f5caa; }}
.day-badge.day-before {{ background: #fff5d6; color: #7a5200; }}
.empty {{ color: #7a8696; padding: 20px; background: #fff; border: 1px solid #dfe4ea; border-radius: 8px; }}
.tab-sep {{ width: 1px; align-self: stretch; background: #dfe4ea; margin: 6px 6px 9px; }}
.tab.tab-main {{ font-weight: 700; color: #24313f; }}
.tab-more {{ align-self: center; margin: 0 0 6px 4px; padding: 6px 10px; border: 1px solid #cbd5e1; border-radius: 6px; background: #fff; color: #516071; font-size: 0.84rem; max-width: 220px; }}
.tab-more.active {{ border-color: #0f5caa; color: #0f5caa; font-weight: 700; }}
.flash-head {{ display: flex; flex-wrap: wrap; align-items: center; gap: 10px 16px; margin-bottom: 12px; }}
.flash-head h2 {{ margin-bottom: 0; }}
.day-tabs {{ display: flex; flex-wrap: wrap; gap: 6px; }}
.day-tab {{ padding: 6px 11px; border: 1px solid #cbd5e1; border-radius: 999px; background: #fff; color: #2c3b4c; cursor: pointer; font-size: 0.84rem; }}
.day-tab .day-date {{ color: #738092; font-size: 0.76rem; margin-left: 3px; }}
.day-tab .day-count {{ display: inline-block; min-width: 20px; margin-left: 5px; padding: 0 6px; border-radius: 999px; background: #eef2f7; color: #4c596a; font-size: 0.76rem; font-weight: 700; text-align: center; }}
.day-tab.active {{ border-color: #0f5caa; background: #0f5caa; color: #fff; font-weight: 700; }}
.day-tab.active .day-date {{ color: #d6e6f8; }}
.day-tab.active .day-count {{ background: #fff; color: #0f5caa; }}
.fresh-strip {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 14px; }}
.fresh-chip {{ display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px; border-radius: 8px; border: 1px solid #dfe4ea; background: #fff; font-size: 0.8rem; color: #47566a; }}
.fresh-chip b {{ color: #24313f; white-space: nowrap; }}
.fresh-chip::before {{ content: ''; width: 8px; height: 8px; border-radius: 50%; background: #9aa5b1; flex: none; }}
.fresh-chip.fresh::before {{ background: #1f9d5c; }}
.fresh-chip.stale {{ border-color: #f0d98b; background: #fffaeb; color: #7a5200; }}
.fresh-chip.stale::before {{ background: #d99a00; }}
.flash-filters {{ display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: flex-end; background: #fff; border: 1px solid #dfe4ea; border-radius: 10px; padding: 10px 14px; margin-bottom: 14px; }}
.flash-filters label {{ display: grid; gap: 4px; font-size: 0.8rem; color: #405166; }}
.flash-filters input, .flash-filters select {{ background: #fff; border: 1px solid #acbdc7; border-radius: 6px; font: inherit; font-size: 0.86rem; color: #213853; padding: 7px 9px; }}
.flash-filters input {{ min-width: 19em; }}
.flash-filter-note {{ font-size: 0.8rem; color: #0f5caa; font-weight: 600; margin-left: auto; }}
.flash-counts {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }}
.flash-count {{ flex: 1 1 150px; background: #fff; border: 1px solid #dfe4ea; border-radius: 10px; padding: 10px 14px; }}
.flash-count .num {{ font-size: 1.6rem; font-weight: 800; line-height: 1.1; }}
.flash-count .lbl {{ font-size: 0.8rem; color: #5c6978; margin-top: 2px; }}
.flash-count.new .num {{ color: #146c43; }}
.flash-count.gone .num {{ color: #a52834; }}
.flash-count.move .num, .flash-count.hint .num {{ color: #4c596a; }}
.flash-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; margin-bottom: 14px; }}
.flash-col {{ background: #fff; border: 1px solid #dfe4ea; border-radius: 10px; padding: 12px 14px; min-width: 0; }}
.flash-col.new {{ border-top: 4px solid #1f9d5c; }}
.flash-col.gone {{ border-top: 4px solid #c23b4a; }}
.flash-col h3 {{ font-size: 1rem; margin-bottom: 10px; }}
.flash-group + .flash-group {{ margin-top: 12px; }}
.flash-group-name {{ font-size: 0.8rem; font-weight: 700; color: #5c6978; margin-bottom: 6px; }}
.fcard {{ border: 1px solid #e3e8ef; border-radius: 8px; padding: 9px 11px; margin-bottom: 7px; background: #fbfcfd; }}
.fcard-title {{ font-weight: 700; font-size: 0.9rem; line-height: 1.45; }}
.fcard-title a {{ color: #0f3f75; text-decoration: none; }}
.fcard-title a:hover {{ text-decoration: underline; }}
.fcard-meta {{ font-size: 0.8rem; color: #5c6978; margin-top: 3px; line-height: 1.5; }}
.fcard-badges {{ display: flex; flex-wrap: wrap; gap: 4px; margin-top: 5px; }}
.badge {{ display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 0.74rem; font-weight: 700; background: #eef2f7; color: #4c596a; white-space: nowrap; }}
.badge.first {{ background: #e9f7ef; color: #146c43; }}
.badge.warn {{ background: #fff5d6; color: #7a5200; }}
.badge.back {{ background: #eaf3ff; color: #0f5caa; }}
.badge.official {{ background: #e9f7ef; color: #146c43; }}
.badge.hint {{ background: #fff1e0; color: #8a4b00; }}
.flash-empty {{ color: #7a8696; font-size: 0.86rem; padding: 6px 0; }}
.flash-more {{ background: #fff; border: 1px solid #dfe4ea; border-radius: 10px; padding: 10px 14px; margin-bottom: 10px; }}
.flash-more summary {{ cursor: pointer; font-weight: 700; font-size: 0.9rem; }}
.flash-more .note {{ margin: 10px 0; }}
.move-row {{ display: grid; grid-template-columns: 92px 70px minmax(0, 1fr) auto; gap: 8px; align-items: baseline; padding: 6px 0; border-top: 1px solid #eef1f5; font-size: 0.84rem; }}
.move-row:first-of-type {{ border-top: 0; }}
.move-row .mv-meta {{ color: #5c6978; font-size: 0.78rem; white-space: nowrap; }}
.camp-toolbar {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }}
.camp-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 10px; }}
.camp-card {{ background: #fff; border: 1px solid #dfe4ea; border-radius: 10px; padding: 11px 13px; }}
.camp-card .fcard-title {{ margin: 5px 0 2px; }}
.camp-card details {{ margin-top: 6px; font-size: 0.78rem; color: #5c6978; }}
.camp-card summary {{ cursor: pointer; }}
@media (max-width: 768px) {{
  .tab-content {{ padding: 12px; }}
  .tab {{ padding: 9px 10px; font-size: 0.8rem; }}
  .header {{ padding: 16px; }}
  .manual-panel {{ grid-template-columns: 1fr; }}
  .manual-actions {{ justify-content: flex-start; }}
  .tabs {{ flex-wrap: nowrap; overflow-x: auto; padding-bottom: 4px; }}
  .tabs .tab, .tabs .tab-more {{ flex: none; white-space: nowrap; }}
  .day-tabs {{ flex-wrap: nowrap; overflow-x: auto; width: 100%; padding-bottom: 4px; }}
  .day-tab {{ flex: none; }}
  .flash-grid {{ grid-template-columns: 1fr; }}
  .flash-filters label {{ flex: 1 1 100%; min-width: 0; }}
  .flash-filters input, .flash-filters select {{ width: 100%; min-width: 0; }}
  .flash-filter-note {{ margin-left: 0; width: 100%; }}
  .move-row {{ grid-template-columns: 1fr; gap: 2px; }}
  .camp-grid {{ grid-template-columns: 1fr; }}
}}
{(ROOT / "templates/deal_catalog.css").read_text(encoding="utf-8")}
</style>
</head>
<body>
<div class="header">
  <h1>旅行会社のクーポン・セール・お得情報</h1>
  <div class="updated">最終更新: {data["generated_at"]}</div>
  <details class="deal-docs"><summary>運用資料</summary><div class="doc-links">
    <a href="{DOC_BASE}/JTB_COUPON_MONITOR_OPERATIONS.md" target="_blank" rel="noopener">運用マニュアル</a>
    <a href="{DOC_BASE}/config/affiliate_links/README.md" target="_blank" rel="noopener">アフィリエイト設定の書き方</a>
    <a href="{DOC_BASE}/CODEX_COUPON_AUDIT.md" target="_blank" rel="noopener">Codex監査の手順</a>
    <a href="{DOC_BASE}/config/provider_registry.json" target="_blank" rel="noopener">会社一覧の設定</a>
    <a href="{WORKFLOW_URL}" target="_blank" rel="noopener">GitHub Actions（手動実行）</a>
    <a href="https://github.com/{REPOSITORY}" target="_blank" rel="noopener">リポジトリ</a>
  </div></details>
</div>
<div class="tabs" id="tabs"></div>
<main id="contents"></main>
<script src="https://unpkg.com/gridjs@6.2.0/dist/gridjs.umd.js"></script>
<script>
const DATA = {data_json};

function escapeHtml(value) {{
  return String(value ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}

function statusCell(value) {{
  if (value === '配布中') return gridjs.html('<span class="status-active">配布中</span>');
  if (value === '配布終了') return gridjs.html('<span class="status-ended">配布終了</span>');
  if (value) return gridjs.html('<span class="status-review">' + escapeHtml(value) + '</span>');
  return '';
}}

function dayCell(value) {{
  const classes = {{ '今日': 'today', '昨日': 'yesterday', '一昨日': 'day-before' }};
  const suffix = classes[value] || '';
  return gridjs.html(`<span class="day-badge ${{suffix}}">${{escapeHtml(value || '')}}</span>`);
}}

function linkCell(value, label = '開く') {{
  if (!value) return '';
  return gridjs.html(`<a href="${{escapeHtml(value)}}" target="_blank" rel="noopener" style="color:#0f5caa;">${{escapeHtml(label)}}</a>`);
}}

const PAGE_LINK_COLUMN_LABELS = {json.dumps({column: label for (site, label), column in zip(PAGE_LINK_SITES, PAGE_LINK_COLUMNS.values())}, ensure_ascii=False)};

function pageLinkStatusCell(value) {{
  if (!value) return '';
  const cls = value === '{PAGE_STATUS_SET}' ? 'status-active' : 'status-ended';
  return gridjs.html(`<span class="${{cls}}">${{escapeHtml(value)}}</span>`);
}}

function pageLinkPanelHtml(provider) {{
  if (!provider.page_link_mode) return '';
  const sites = provider.page_link_sites || [];
  const source = {{
    secrets: 'Secrets の表',
    previous_dashboard: '前回のダッシュボードから引き継ぎ（Secrets を戻さずに作った回）',
    none: '表なし（Secrets にまだ入っていない）',
  }}[provider.page_link_table_source] || provider.page_link_table_source || '';
  const head = sites.map(site => `<th>${{escapeHtml(site.label)}}</th>`).join('');
  const body = (provider.page_link_pages || []).map(page => {{
    const links = sites.map(site => {{
      const url = (page.links || {{}})[site.key];
      return `<td>${{url ? `<a href="${{escapeHtml(url)}}" target="_blank" rel="noopener">${{escapeHtml(site.label)}}用</a>` : '<span class="status-ended">なし</span>'}}</td>`;
    }}).join('');
    const pageUrl = page.page_url ? `<a href="${{escapeHtml(page.page_url)}}" target="_blank" rel="noopener">${{escapeHtml(page.page_url)}}</a>` : '（掲載ページ不明）';
    const status = page.status === '{PAGE_STATUS_SET}' ? '<span class="status-active">設定済み</span>' : `<span class="status-ended">${{escapeHtml(page.status || '')}}</span>`;
    const watched = (provider.extra_pages || []).find(item => item.url === page.page_url);
    const pageName = page.page_name || (watched ? `${{watched.label}}（表に無い）` : '（表に無いページ）');
    return `<tr><td>${{escapeHtml(pageName)}}<br><small>${{pageUrl}}</small></td><td>${{escapeHtml(page.active_count)}} / ${{escapeHtml(page.count)}}</td><td>${{status}}</td>${{links}}</tr>`;
  }}).join('');
  const extraPages = (provider.extra_pages || []).map(page => `
    <li><a href="${{escapeHtml(page.url)}}" target="_blank" rel="noopener">${{escapeHtml(page.label)}}</a>
      — ${{page.ok ? `取得 ${{escapeHtml(formatCheckTime(page.checked_at))}}・${{escapeHtml(page.count)}}件` : `<span class="status-ended">取得失敗</span>（前回分 ${{escapeHtml(page.count)}}件を表示・最後の成功 ${{escapeHtml(formatCheckTime(page.last_success_at))}}）`}}</li>`).join('');
  return `<div class="manual-panel page-link-panel">
    <div style="width:100%">
      <div class="manual-title">掲載ページとリンク</div>
      <div class="manual-hint">券が載っているページ（詳細URL）から、サイト別のリンクを表で選びます。分類や語では選びません。表に無いページの券は「未設定」で、記事へ入れずに止めます。表の出どころ: ${{escapeHtml(source)}}</div>
      <table class="page-link-table"><thead><tr><th>掲載ページ</th><th>配布中 / 全件</th><th>リンク設定</th>${{head}}</tr></thead><tbody>${{body || '<tr><td colspan="9">券がありません</td></tr>'}}</tbody></table>
      ${{extraPages ? `<div class="manual-hint">クーポン一覧の外で見張っているページ</div><ul style="margin:4px 0 0 18px; padding:0;">${{extraPages}}</ul>` : ''}}
    </div>
  </div>`;
}}

function hintStatusCell(value) {{
  if (!value) return '';
  const cls = value === '新規' ? 'kind-campaign' : 'kind-coupon';
  return gridjs.html(`<span class="kind-badge ${{cls}}">${{escapeHtml(value)}}</span>`);
}}

function templateCell(value) {{
  if (!value) return '';
  return gridjs.html(`<button type="button" class="filter-btn hint-copy-btn" data-template="${{escapeHtml(value)}}">雛形をコピー</button>`);
}}

function attachHintCopyButtons(section) {{
  section.querySelectorAll('.hint-copy-btn').forEach(button => {{
    button.addEventListener('click', event => copyText(button.dataset.template || '', event.currentTarget));
  }});
}}

function kindCell(value) {{
  if (!value) return '';
  const cls = value === 'クーポン' ? 'kind-coupon' : 'kind-campaign';
  return gridjs.html(`<span class="kind-badge ${{cls}}">${{escapeHtml(value)}}</span>`);
}}

function imageCell(value) {{
  if (!value) return '';
  const safeValue = escapeHtml(value);
  return gridjs.html(`<a class="evidence-link" href="${{safeValue}}" target="_blank" rel="noopener"><img class="evidence-thumb" src="${{safeValue}}" alt="公式画面のクーポン画像" loading="lazy"></a>`);
}}

function visibilityCell(value) {{
  if (value === '表示中') return gridjs.html('<span class="official-visible">表示中</span>');
  return escapeHtml(value || '');
}}

function copyTableData(rows, columns, button) {{
  const header = columns.join('\\t');
  const body = rows.map(row => columns.map(col => String(row[col] || '').replace(/\\n/g, ' ')).join('\\t')).join('\\n');
  navigator.clipboard.writeText(header + '\\n' + body).then(() => {{
    if (!button) return;
    const text = button.textContent;
    button.textContent = 'コピー完了';
    button.classList.add('copied');
    setTimeout(() => {{
      button.textContent = text;
      button.classList.remove('copied');
    }}, 1600);
  }});
}}

function copyText(value, button) {{
  navigator.clipboard.writeText(value).then(() => {{
    if (!button) return;
    const text = button.textContent;
    button.textContent = 'コピー完了';
    button.classList.add('copied');
    setTimeout(() => {{
      button.textContent = text;
      button.classList.remove('copied');
    }}, 1600);
  }});
}}

function checkTypeLabel(value) {{
  const labels = {{
    official_monitor: '公式監視',
    official_page_candidate: '公式ページ＋Codex監査候補',
    snapshot_url_check: '既存URL確認',
  }};
  return labels[value] || value || '未実行';
}}

function checkStatusLabel(value) {{
  const labels = {{
    success: '正常',
    unchanged: '変更なし',
    baseline_pending: '初回基準・監査待ち',
    audit_pending: 'Codex監査待ち',
    audit_held: 'ユーザー確認待ち',
    snapshot_checked: 'URL確認済み',
    warning: '要確認',
    needs_review: '要確認（取得数が急減）',
    error: '失敗',
    no_data: 'データなし',
  }};
  return labels[value] || value || '未実行';
}}

function formatCheckTime(value) {{
  if (!value) return 'なし';
  return String(value).replace('T', ' ').replace(/\\.\\d+/, '').replace('+09:00', ' JST');
}}

function checkStatusHtml(provider) {{
  const status = provider.check_status || {{}};
  if (!status.completed_at) {{
    return '<span class="check-pill check-none">未実行</span><span class="manual-meta">最終チェック: なし</span>';
  }}
  const key = String(status.status || 'none').replace(/[^a-z0-9_-]/gi, '');
  const details = [];
  details.push(`<span class="check-pill check-${{escapeHtml(key)}}">${{escapeHtml(checkStatusLabel(status.status))}}</span>`);
  details.push(`<span class="manual-meta">${{escapeHtml(checkTypeLabel(status.check_type))}}</span>`);
  details.push(`<span class="manual-meta">最終実行: ${{escapeHtml(formatCheckTime(status.completed_at))}}</span>`);
  details.push(`<span class="manual-meta">公式取得: ${{escapeHtml(formatCheckTime(status.official_fetched_at))}}</span>`);
  details.push(`<span class="manual-meta">URL確認日時: ${{escapeHtml(formatCheckTime(status.url_checked_at))}}</span>`);
  details.push(`<span class="manual-meta">データ日: ${{escapeHtml(provider.data_date || status.data_date || '不明')}}</span>`);
  details.push(`<span class="manual-meta">鮮度: ${{escapeHtml(provider.freshness_label || '不明')}}</span>`);
  details.push(`<span class="manual-meta">Codex監査: ${{escapeHtml(provider.ai_label || '対象外')}}</span>`);
  details.push(`<span class="manual-meta">件数: ${{escapeHtml(provider.count_display_label ?? provider.count_label ?? provider.rows.length)}}</span>`);
  if (provider.manual_source_count) {{
    details.push(`<span class="manual-meta">ログイン・画面確認待ち: ${{escapeHtml(provider.manual_source_count)}}ページ</span>`);
  }}
  if (status.audit_source_count !== undefined) {{
    details.push(`<span class="manual-meta">代表公開ページ: ${{escapeHtml(status.audit_source_count)}}ページ</span>`);
  }}
  if (status.discovered_source_count) {{
    details.push(`<span class="manual-meta">入口から発見: ${{escapeHtml(status.discovered_source_count)}}ページ</span>`);
  }}
  if (status.checked_url_count !== undefined) {{
    details.push(`<span class="manual-meta">URL確認: ${{escapeHtml(status.ok_url_count ?? 0)}}/${{escapeHtml(status.checked_url_count ?? 0)}}</span>`);
  }}
  if (status.error) {{
    details.push(`<span class="manual-meta">エラー: ${{escapeHtml(status.error)}}</span>`);
  }}
  return details.join('');
}}

function visualObservationNote(provider) {{
  const visual = provider.visual_summary || {{}};
  if (!visual.official_checked_at) return '';
  const successfulRegions = visual.successful_region_count ?? visual.region_count;
  const regionCoverage = successfulRegions
    ? ` / 取得地域: ${{escapeHtml(successfulRegions)}}/${{escapeHtml(visual.region_count || successfulRegions)}}`
    : '';
  const tabCounts = Object.entries(visual.tab_counts || {{}})
    .map(([label, count]) => `${{escapeHtml(label)}} ${{escapeHtml(count)}}件`)
    .join(' / ');
  return `<br>公式画面確認: ${{escapeHtml(formatCheckTime(visual.official_checked_at))}} / 表示地域: ${{escapeHtml(visual.official_area || '未確認')}}${{regionCoverage}}${{tabCounts ? ' / ' + tabCounts : ''}}`;
}}

function visualObservationStats(provider) {{
  const visual = provider.visual_summary || {{}};
  if (!visual.official_checked_at) return '';
  const imageCount = visual.derived_image_count ?? visual.visible_count ?? 0;
  const isRegional = Number(visual.region_count || 0) > 1;
  const captureStat = visual.capture_count === undefined
    ? `<span class="stat">証拠画像 ${{escapeHtml(imageCount)}} 枚</span>`
    : `<span class="stat">画面撮影 ${{escapeHtml(visual.capture_count)}} 回 → 個別画像 ${{escapeHtml(imageCount)}} 枚</span>`;
  return `
    <span class="stat active">${{isRegional ? '内容別ユニーク' : '公式画面に表示'}} ${{escapeHtml(visual.visible_count ?? 0)}} 件</span>
    ${{isRegional ? `<span class="stat active">地域別延べ表示 ${{escapeHtml(visual.regional_visible_count ?? visual.visible_count ?? 0)}} 件</span>` : ''}}
    <span class="stat review">HTML内の非表示${{isRegional ? '（延べ）' : ''}} ${{escapeHtml(visual.hidden_dom_count ?? 0)}} 件</span>
    ${{captureStat}}
  `;
}}

function manualSourceQueueHtml(provider) {{
  const sources = provider.manual_sources || [];
  if (!sources.length) return '';
  const items = sources.map(source => `
    <li>
      <a href="${{escapeHtml(source.url)}}" target="_blank" rel="noopener">${{escapeHtml(source.purpose)}}</a>
      — ${{escapeHtml(source.access_label)}}：${{escapeHtml(source.reason)}}
    </li>`).join('');
  return `<details class="source-queue">
    <summary>自動取得外の確認待ち ${{escapeHtml(sources.length)}}ページ</summary>
    <ul>${{items}}</ul>
  </details>`;
}}

function manualPanelHtml(provider) {{
  const command = escapeHtml(provider.manual_gh_command || '');
  return `<div class="manual-panel">
    <div>
      <div class="manual-title">${{provider.on_demand ? '深掘りを依頼' : '手動チェック'}}</div>
      <span class="manual-meta">監視区分: ${{escapeHtml(provider.monitor_mode || '')}} / ${{escapeHtml(provider.check_frequency_label || '')}}</span>
      ${{provider.on_demand ? `<span class="manual-meta">最終深掘り: ${{escapeHtml(formatCheckTime(provider.deep_dive_at))}}</span>` : ''}}
      <span class="manual-meta">ASP設定: ${{escapeHtml(provider.asp_setup_status || 'なし')}}</span>
      ${{checkStatusHtml(provider)}}
      <div class="manual-hint">${{provider.jp_only ? '海外IPのGitHub Actionsからは拒否されるため、日本のMacで下のコマンドを実行してください。' : '会社別に実行できます。GitHub Actions画面を開くか、下のコマンドをターミナルで実行してください。'}}</div>
      ${{manualSourceQueueHtml(provider)}}
      ${{providerHintHtml(provider)}}
    </div>
    <div class="manual-actions">
      ${{provider.jp_only ? '' : `<button type="button" class="manual-run-btn">${{provider.on_demand ? '深掘りを実行（GitHub）' : '手動チェック'}}</button>`}}
      <button type="button" class="copy-gh-btn">コマンドコピー</button>
    </div>
    <code class="manual-command">${{command}}</code>
  </div>`;
}}

function attachManualActions(section, provider) {{
  const runButton = section.querySelector('.manual-run-btn');
  if (runButton) {{
    runButton.addEventListener('click', () => window.open(provider.manual_action_url, '_blank', 'noopener'));
  }}
  const copyButton = section.querySelector('.copy-gh-btn');
  if (copyButton) {{
    copyButton.addEventListener('click', event => copyText(provider.manual_gh_command || '', event.currentTarget));
  }}
}}

function buildColumns(columns) {{
  return columns.map(col => {{
    const base = {{ name: col }};
    if (col === '対象日') {{ base.formatter = cell => dayCell(cell); base.width = '86px'; }}
    if (col === '詳細URL') {{ base.formatter = cell => linkCell(cell); base.width = '70px'; }}
    if (col === 'ASP計測リンク') {{ base.formatter = cell => linkCell(cell, 'ASP'); base.width = '80px'; }}
    if (PAGE_LINK_COLUMN_LABELS[col]) {{ base.formatter = cell => linkCell(cell, PAGE_LINK_COLUMN_LABELS[col]); base.width = '96px'; }}
    if (col === '{PAGE_STATUS_COLUMN}') {{ base.formatter = cell => pageLinkStatusCell(cell); base.attributes = () => ({{ style: 'min-width:150px' }}); }}
    if (col === '{PAGE_NAME_COLUMN}') base.attributes = () => ({{ style: 'min-width:160px' }});
    if (['見つけた場所', '公式URL'].includes(col)) {{ base.formatter = cell => linkCell(cell); base.width = '90px'; }}
    if (col === '状態') {{ base.formatter = cell => hintStatusCell(cell); base.attributes = () => ({{ style: 'min-width:120px; white-space:nowrap' }}); }}
    if (col === '登録用の雛形') {{ base.formatter = cell => templateCell(cell); base.attributes = () => ({{ style: 'min-width:150px' }}); }}
    if (['根拠', '題名'].includes(col)) base.attributes = () => ({{ style: 'min-width:240px' }});
    if (['種別', '確度', '観測日', '会社'].includes(col) && DATA.columns.hints.includes(col)) base.attributes = () => ({{ style: 'white-space:nowrap; min-width:90px' }});
    if (['割引・コード', '期間'].includes(col)) base.attributes = () => ({{ style: 'min-width:160px' }});
    if (col === '種別') {{ base.formatter = cell => kindCell(cell); base.attributes = () => ({{ style: 'min-width:120px; white-space:nowrap' }}); }}
    if (col === 'ID') base.attributes = () => ({{ style: 'min-width:150px' }});
    if (col === '公式画像') {{ base.formatter = cell => imageCell(cell); base.width = '112px'; }}
    if (col === '公式表示') {{ base.formatter = cell => visibilityCell(cell); base.width = '88px'; }}
    if (col === '配布状況') base.formatter = cell => statusCell(cell);
    if (col === '会社') base.attributes = () => ({{ style: 'min-width:130px' }});
    if (['タイトル', '次アクション'].includes(col)) base.attributes = () => ({{ style: 'min-width:260px' }});
    if (col === '条件') base.attributes = () => ({{ style: 'min-width:300px' }});
    return base;
  }});
}}

function statsHtml(rows) {{
  const active = rows.filter(row => row['配布状況'] === '配布中').length;
  const ended = rows.filter(row => row['配布状況'] === '配布終了').length;
  const review = rows.filter(row => row['配布状況'] && !['配布中', '配布終了'].includes(row['配布状況'])).length;
  return `<div class="stats">
    <span class="stat">全 ${{rows.length}} 件</span>
    <span class="stat active">配布中 ${{active}} 件</span>
    <span class="stat ended">配布終了 ${{ended}} 件</span>
    <span class="stat review">要確認 ${{review}} 件</span>
  </div>`;
}}

function renderGrid(container, rows, columns, options = {{}}) {{
  const sourceRows = rows || [];
  if (sourceRows.length === 0 && !options.dayFilter) {{
    container.innerHTML += `<div class="empty">${{escapeHtml(options.emptyText || '表示できるクーポンデータはまだありません。')}}</div>`;
    return;
  }}
  let currentFilter = 'all';
  let currentDay = options.defaultDay || 'all';
  let currentRegion = 'all';
  let visibleCols = [...columns];
  let grid = null;
  const dayFilterDates = options.dayFilterDates || [];
  const dayButtons = options.dayFilter ? [
    '<button class="filter-btn day-filter-btn' + (currentDay === 'all' ? ' active' : '') + '" data-day="all">1週間比較 ' + sourceRows.length + '</button>',
    ...dayFilterDates.map(item => {{
      const count = sourceRows.filter(row => row['対象日'] === item.label).length;
      const active = currentDay === item.label ? ' active' : '';
      return '<button class="filter-btn day-filter-btn' + active + '" data-day="' + escapeHtml(item.label) + '">' + escapeHtml(item.label) + ' ' + count + '</button>';
    }})
  ].join('') : '';
  const sectionLinkButtons = (options.sectionLinks || []).map(item => {{
    return '<button class="filter-btn section-link-btn" type="button" data-target="' + escapeHtml(item.target) + '">' + escapeHtml(item.label) + '</button>';
  }}).join('');
  const regionSelect = (options.regionFilters || []).length
    ? '<label class="region-filter-label">表示地域<select class="region-filter-select">' +
      '<option value="all">全地域</option>' +
      options.regionFilters.map(item => '<option value="' + escapeHtml(item.code) + '">' + escapeHtml(item.label) + '</option>').join('') +
      '</select></label>'
    : '';

  const toolbar = document.createElement('div');
  toolbar.className = 'toolbar';
  toolbar.innerHTML = `
    ${{dayButtons}}
    ${{options.filter ? '<button class="filter-btn active" data-filter="all">すべて</button><button class="filter-btn" data-filter="active">配布中</button><button class="filter-btn" data-filter="ended">配布終了</button><button class="filter-btn" data-filter="review">要確認</button>' : ''}}
    ${{regionSelect}}
    ${{sectionLinkButtons}}
    <button class="col-toggle-btn" type="button">列の表示</button>
    <button class="copy-btn" type="button">コピー</button>
  `;
  container.appendChild(toolbar);

  const colPanel = document.createElement('div');
  colPanel.className = 'col-panel';
  columns.forEach(col => {{
    const chip = document.createElement('span');
    chip.className = 'col-chip on';
    chip.textContent = col;
    chip.addEventListener('click', () => {{
      if (chip.classList.contains('on')) {{
        if (visibleCols.length <= 1) return;
        chip.className = 'col-chip off';
        visibleCols = visibleCols.filter(item => item !== col);
      }} else {{
        chip.className = 'col-chip on';
        const index = columns.indexOf(col);
        visibleCols.splice(visibleCols.reduce((pos, item) => columns.indexOf(item) < index ? pos + 1 : pos, 0), 0, col);
      }}
      rebuild();
    }});
    colPanel.appendChild(chip);
  }});
  container.appendChild(colPanel);

  const gridDiv = document.createElement('div');
  container.appendChild(gridDiv);

  function filteredRows() {{
    let body = [...sourceRows];
    if (options.dayFilter && currentDay !== 'all') {{
      body = body.filter(row => row['対象日'] === currentDay);
    }}
    if (currentRegion !== 'all') {{
      body = body.filter(row => Array.isArray(row._region_codes) && row._region_codes.includes(currentRegion));
    }}
    if (currentFilter === 'active') return body.filter(row => row['配布状況'] === '配布中');
    if (currentFilter === 'ended') return body.filter(row => row['配布状況'] === '配布終了');
    if (currentFilter === 'review') return body.filter(row => row['配布状況'] && !['配布中', '配布終了'].includes(row['配布状況']));
    return body;
  }}

  function rebuild() {{
    const body = filteredRows();
    grid.updateConfig({{
      columns: buildColumns(visibleCols),
      data: body.map(row => visibleCols.map(col => row[col] || '')),
    }}).forceRender();
  }}

  toolbar.querySelector('.col-toggle-btn').addEventListener('click', () => colPanel.classList.toggle('open'));
  toolbar.querySelector('.copy-btn').addEventListener('click', event => copyTableData(filteredRows(), visibleCols, event.currentTarget));
  const regionSelectElement = toolbar.querySelector('.region-filter-select');
  if (regionSelectElement) {{
    regionSelectElement.addEventListener('change', () => {{
      currentRegion = regionSelectElement.value || 'all';
      rebuild();
    }});
  }}
  toolbar.querySelectorAll('.section-link-btn').forEach(button => {{
    button.addEventListener('click', () => {{
      const target = document.getElementById(button.dataset.target || '');
      if (target) target.scrollIntoView({{ behavior: 'smooth', block: 'start' }});
    }});
  }});
  toolbar.querySelectorAll('.day-filter-btn').forEach(button => {{
    button.addEventListener('click', () => {{
      currentDay = button.dataset.day;
      toolbar.querySelectorAll('.day-filter-btn').forEach(item => item.className = 'filter-btn day-filter-btn');
      button.classList.add('active');
      rebuild();
    }});
  }});
  toolbar.querySelectorAll('.filter-btn[data-filter]').forEach(button => {{
    button.addEventListener('click', () => {{
      currentFilter = button.dataset.filter;
      toolbar.querySelectorAll('.filter-btn[data-filter]').forEach(item => item.className = 'filter-btn');
      if (currentFilter === 'active') button.classList.add('active-green');
      else if (currentFilter === 'ended') button.classList.add('active-red');
      else if (currentFilter === 'review') button.classList.add('active-yellow');
      else button.classList.add('active');
      rebuild();
    }});
  }});

  grid = new gridjs.Grid({{
    columns: buildColumns(visibleCols),
    data: filteredRows().map(row => visibleCols.map(col => row[col] || '')),
    search: true,
    sort: true,
    pagination: {{ limit: options.limit || 50 }},
    fixedHeader: true,
    language: {{
      search: {{ placeholder: '検索...' }},
      noRecordsFound: '該当する変動はありません',
      pagination: {{ previous: '前へ', next: '次へ', showing: '', of: '/', to: '〜', results: () => '件' }},
      error: '表の読み込みに失敗しました。タブを開き直すと作り直します。',
    }},
  }});
  grid.render(gridDiv);
  GRIDS.push({{ grid, element: gridDiv }});
}}

// 表を作り終える前に別のタブへ移ると、grid.jsが読み込み失敗の表示で止まることがある。
// タブを開き直したときに、失敗の表示が残っている表だけ作り直す。
const GRIDS = [];
function retryFailedGrids(content) {{
  GRIDS.filter(item => content.contains(item.element) && item.element.querySelector('.gridjs-error'))
    .forEach(item => item.grid.forceRender());
}}

function renderSummary(container) {{
  const totalProviders = DATA.providers.length;
  const withRows = DATA.providers.filter(provider => provider.rows.length > 0).length;
  const dailyProviders = DATA.providers.filter(provider => provider.check_frequency === 'daily').length;
  const fiveDayProviders = DATA.providers.filter(provider => provider.check_frequency === 'every_5_days').length;
  const onDemandProviders = DATA.providers.filter(provider => provider.on_demand);
  const pendingAudits = DATA.providers.reduce((sum, provider) => sum + (provider.pending_audit_count || 0), 0);
  const pageLinkUnset = DATA.providers.reduce((sum, provider) => sum + (provider.page_link_unset_count || 0), 0);
  const pageLinkProviders = DATA.providers.filter(provider => provider.page_link_mode).map(provider => provider.label).join('・');
  const hintTotal = (DATA.hint_rows || []).length;
  const hintNew = (DATA.hint_rows || []).filter(row => row['状態'] === '新規').length;
  const officialProviders = DATA.providers.filter(provider => ['official_monitor', 'official_page_candidate'].includes(provider.check_status?.check_type));
  const officialCoupons = officialProviders.reduce((sum, provider) => sum + provider.rows.length, 0);
  const snapshotProviders = DATA.providers.filter(provider => provider.check_status?.check_type === 'snapshot_url_check').length;
  const recentChanges = DATA.recent_change_rows.length;
  const todayFilter = DATA.recent_change_dates[0] || null;
  const todayChanges = todayFilter ? DATA.recent_change_rows.filter(row => row['対象日'] === todayFilter.label).length : 0;
  const primaryChangeLabel = todayFilter ? `${{todayFilter.label}}の変動` : '当日変動';
  const dateLabels = DATA.recent_change_dates.map(item => `${{item.label}}: ${{item.date}}`).join(' / ');
  container.innerHTML = `
    <div class="section">
      <h2>全社サマリー</h2>
      <div class="stats">
        ${{pageLinkProviders ? `<span class="stat ${{pageLinkUnset ? 'ended' : 'active'}}">${{escapeHtml(pageLinkProviders)}}のリンク未設定 ${{pageLinkUnset}} 件</span>` : ''}}
        <span class="stat">対象会社 ${{totalProviders}} 社</span>
        <span class="stat active">保存データあり ${{withRows}} 社</span>
        <span class="stat">定期で取得 ${{dailyProviders}} 社</span>
        ${{fiveDayProviders ? `<span class="stat">5日ごと ${{fiveDayProviders}} 社</span>` : ''}}
        <span class="stat">指定時だけ深掘り ${{onDemandProviders.length}} 社</span>
        <span class="stat review">Codex監査待ち ${{pendingAudits}} 件</span>
        <span class="stat">未確認の候補 ${{hintTotal}} 件（新規 ${{hintNew}}）</span>
        <span class="stat active">公式取得クーポン ${{officialCoupons}} 件</span>
        <span class="stat review">旧URL確認 ${{snapshotProviders}} 社</span>
        <span class="stat review">${{escapeHtml(primaryChangeLabel)}} ${{todayChanges}} 件</span>
        <span class="stat review">過去1週間 ${{recentChanges}} 件</span>
      </div>
    </div>
  `;
  const changeSection = document.createElement('div');
  changeSection.className = 'section';
  changeSection.innerHTML = `
    <h2>その日のクーポン変動</h2>
    <div class="note">旧記事・手元JSONのURL生存確認だけの件数は「公式取得クーポン」に含めません。公式ページに載り続けている間の配布終了・再開は、この表と件数には入れず、速報タブの「在庫の出入り」に出します。対象日: ${{escapeHtml(dateLabels)}}</div>
  `;
  container.appendChild(changeSection);
  renderGrid(changeSection, DATA.recent_change_rows, DATA.columns.recent_logs, {{
    dayFilter: true,
    dayFilterDates: DATA.recent_change_dates,
    defaultDay: todayFilter ? todayFilter.label : 'all',
    limit: 50,
  }});
  const summarySection = document.createElement('div');
  summarySection.className = 'section';
  summarySection.innerHTML = '<h2>全社一覧</h2>';
  container.appendChild(summarySection);
  renderGrid(summarySection, DATA.summary_rows, DATA.columns.summary, {{
    limit: 50,
  }});
  renderDeepDiveSection(container, onDemandProviders);
  renderHintSection(container);
}}

function hintRunNote() {{
  const run = DATA.hint_run || {{}};
  if (!run.completed_at) return 'まだGrok検索は実行されていません。';
  return `最終実行: ${{escapeHtml(formatCheckTime(run.completed_at))}} / 対象 ${{escapeHtml(run.provider_count ?? 0)}} 社 / 失敗 ${{escapeHtml(run.error_count ?? 0)}} 社`;
}}

function renderHintSection(container) {{
  const section = document.createElement('div');
  section.className = 'section';
  section.innerHTML = `
    <h2>未確認の候補（外部情報）</h2>
    <div class="note">Grokがweb検索（Xの投稿・公式・ニュース）で見つけた<strong>未確認の情報</strong>です。公式ページで確かめるまで記事には使いません。常時6社は毎朝、指定時の会社は月曜だけ更新します。「新規」は登録済みの公式ページにも既知のクーポン題名にも一致しなかったもの、「既知」はすでに把握済みのものです。確度は 高＝公式ページで確認、中＝複数の非公式情報、低＝X投稿1件などの単一情報。公式ドメイン上のURLが取れた候補は「雛形をコピー」で <code>official_sources</code> へ足す形をコピーできます（毎日取得の会社は、条件に合う新しい公式ページを自動で監視先に足し、公式ページで確かめた分だけ本表へ入ります）。<br>${{hintRunNote()}}</div>
  `;
  container.appendChild(section);
  renderGrid(section, DATA.hint_rows || [], DATA.columns.hints, {{
    limit: 50,
    emptyText: '候補はまだありません。',
  }});
  attachHintCopyButtons(section);
}}

function providerHintHtml(provider) {{
  const rows = provider.hint_rows || [];
  if (!rows.length && !provider.hint_error) return '';
  const items = rows.map(row => `
    <li>
      <span class="kind-badge ${{row['状態'] === '新規' ? 'kind-campaign' : 'kind-coupon'}}">${{escapeHtml(row['状態'])}}</span>
      ${{escapeHtml(row['題名'])}}（${{escapeHtml(row['種別'])}} / 確度: ${{escapeHtml(row['確度'])}}）
      ${{row['公式URL'] ? `<a href="${{escapeHtml(row['公式URL'])}}" target="_blank" rel="noopener">公式</a>` : ''}}
      ${{row['見つけた場所'] ? `<a href="${{escapeHtml(row['見つけた場所'])}}" target="_blank" rel="noopener">出どころ</a>` : ''}}
      <br><span class="manual-meta">根拠: ${{escapeHtml(row['根拠'] || '')}} ${{row['観測日'] ? '/ ' + escapeHtml(row['観測日']) : ''}}</span>
    </li>`).join('');
  const errorNote = provider.hint_error ? `<li>前回のGrok検索は失敗しました: ${{escapeHtml(provider.hint_error)}}</li>` : '';
  return `<details class="source-queue">
    <summary>未確認の候補（外部情報） ${{escapeHtml(rows.length)}} 件（新規 ${{escapeHtml(provider.hint_new_count || 0)}}）— ${{escapeHtml(formatCheckTime(provider.hint_generated_at))}}</summary>
    <ul>${{items}}${{errorNote}}</ul>
  </details>`;
}}

function renderDeepDiveSection(container, providers) {{
  const section = document.createElement('div');
  section.className = 'section';
  const deepReady = providers.filter(provider => (provider.coverage_status || '').startsWith('official_') || provider.coverage_status === 'auto_on_demand');
  const cards = deepReady.map(provider => `
    <div class="deep-card" data-provider="${{escapeHtml(provider.id)}}">
      <div class="deep-name">${{escapeHtml(provider.label)}}</div>
      <div class="deep-meta">取得: ${{escapeHtml(provider.coverage_label)}}<br>最終深掘り: ${{escapeHtml(formatCheckTime(provider.deep_dive_at))}} / 監査待ち: ${{escapeHtml(provider.pending_audit_count || 0)}} 件<br>ASP設定: ${{escapeHtml(provider.asp_setup_status || 'なし')}}<br>未確認の候補: ${{escapeHtml(provider.hint_rows ? provider.hint_rows.length : 0)}} 件（新規 ${{escapeHtml(provider.hint_new_count || 0)}}）</div>
      <div class="deep-actions">
        <button type="button" class="deep-run-btn">GitHubで深掘り</button>
        <button type="button" class="deep-copy-gh-btn">ghコマンド</button>
        <button type="button" class="deep-copy-local-btn">手元コマンド</button>
      </div>
    </div>`).join('');
  section.innerHTML = `
    <h2>指定時に深掘りする会社</h2>
    <div class="note">この一覧の会社は毎朝の自動チェックでは動きません。調べたいときだけ「GitHubで深掘り」を押すか、コピーしたコマンドを実行してください。公式ページの変更はCodex監査候補として保存され、監査後にこのダッシュボードへ反映されます。</div>
    <div class="deep-list">${{cards || '<div class="empty">深掘りできる会社はまだ登録されていません。</div>'}}</div>
  `;
  container.appendChild(section);
  section.querySelectorAll('.deep-card').forEach(card => {{
    const provider = providers.find(item => item.id === card.dataset.provider);
    if (!provider) return;
    card.querySelector('.deep-run-btn').addEventListener('click', () => window.open(provider.manual_action_url, '_blank', 'noopener'));
    card.querySelector('.deep-copy-gh-btn').addEventListener('click', event => copyText(provider.manual_gh_command || '', event.currentTarget));
    card.querySelector('.deep-copy-local-btn').addEventListener('click', event => copyText(provider.local_deep_command || '', event.currentTarget));
  }});
}}

function renderProvider(container, provider) {{
  const active = provider.rows.filter(row => row['配布状況'] === '配布中').length;
  const ended = provider.rows.filter(row => row['配布状況'] === '配布終了').length;
  const review = provider.rows.filter(row => row['配布状況'] && !['配布中', '配布終了'].includes(row['配布状況'])).length;
  const campaigns = provider.rows.filter(row => row['種別'] && row['種別'] !== 'クーポン').length;
  const visualColumns = ['公式表示', '公式画像', '表示タブ', '表示地域', '公式確認時刻'];
  const hasVisualEvidence = provider.rows.some(row => row['公式表示'] || row['公式画像']);
  const couponColumns = hasVisualEvidence
    ? DATA.columns.coupons
    : DATA.columns.coupons.filter(column => !visualColumns.includes(column));
  const visibleCouponColumns = (provider.id === 'jtb'
    ? couponColumns
    : couponColumns.filter(column => !{json.dumps(JTB_CATEGORY_COLUMNS, ensure_ascii=False)}.includes(column)))
    .filter(column => !provider.rows.length || provider.rows.some(row => row[column]));
  const countStats = provider.count_status === 'confirmed'
    ? `<span class="stat">${{escapeHtml(provider.count_noun || '全')}} ${{escapeHtml(provider.count_label ?? provider.rows.length)}} 件</span>
        <span class="stat active">配布中 ${{active}} 件</span>
        <span class="stat ended">配布終了 ${{ended}} 件</span>
        <span class="stat review">要確認 ${{review}} 件</span>`
    : `<span class="stat review">${{escapeHtml(provider.count_noun || 'クーポン')}} ${{escapeHtml(provider.count_label)}}</span>
        <span class="stat">${{escapeHtml(provider.count_detail)}}</span>`;
  container.innerHTML = `
    <div class="section">
      <h2>${{escapeHtml(provider.label)}}</h2>
      <div class="note">
        対象サイト: ${{escapeHtml(provider.site_targets.join(' / ') || '未設定')}}<br>
        取得状態: ${{escapeHtml(provider.coverage_label)}} / 監視区分: ${{escapeHtml(provider.monitor_mode)}}（${{escapeHtml(provider.check_frequency_label)}}） / 分類: ${{escapeHtml(provider.classification)}} / 最新データ: ${{escapeHtml(provider.latest_file || 'なし')}}<br>
        ${{escapeHtml(provider.note || '')}}${{visualObservationNote(provider)}}
      </div>
      <div class="stats">
        ${{provider.page_link_mode ? `<span class="stat ${{provider.page_link_unset_count ? 'ended' : 'active'}}">リンク未設定 ${{escapeHtml(provider.page_link_unset_count || 0)}} 件</span>` : ''}}
        ${{countStats}}
        ${{campaigns ? `<span class="stat">キャンペーン系 ${{campaigns}} 件</span>` : ''}}
        ${{visualObservationStats(provider)}}
      </div>
      ${{pageLinkPanelHtml(provider)}}
      ${{manualPanelHtml(provider)}}
    </div>
  `;
  const section = container.querySelector('.section');
  attachManualActions(section, provider);
  renderGrid(section, provider.rows, visibleCouponColumns, {{
    filter: true,
    regionFilters: provider.region_filters || [],
    limit: 50,
    sectionLinks: [
      {{ label: '過去1週間の変動比較', target: `${{provider.id}}-recent-changes` }},
      {{ label: '変動ログ', target: `${{provider.id}}-change-log` }},
    ],
  }});
  if ((provider.extra_page_rows || []).length) {{
    const extraSection = document.createElement('div');
    extraSection.className = 'section';
    extraSection.innerHTML = '<h2>クーポン一覧の外のページの券</h2><div class="note">中四国LINEなど、クーポン一覧（campaign/shisaku）に載らない券です。上の件数には含めません。リンクは「掲載ページとリンク」の表で選びます。</div>';
    container.appendChild(extraSection);
    const extraColumns = DATA.columns.coupons.filter(column => provider.extra_page_rows.some(row => row[column]));
    renderGrid(extraSection, provider.extra_page_rows, extraColumns, {{ filter: true, limit: 50 }});
  }}
  if (provider.id === 'jtb' && (provider.article_category_sources || []).length) {{
    const sourceSection = document.createElement('div');
    sourceSection.className = 'section';
    sourceSection.innerHTML = '<h2>記事カテゴリ別の公式取得元</h2><div class="note">公開一覧のクーポン件数には含めません。メール・LINE配信やSNS投稿の個別内容は、受信・画面確認が必要です。</div>';
    container.appendChild(sourceSection);
    renderGrid(sourceSection, provider.article_category_sources.map(source => ({{
      '記事カテゴリ': source.article_category,
      '公式URL': source.source_url,
      '取得状態': ({{public_page_observed: '公開ページ取得済み', redirected_review_required: '転送先の確認が必要', recipient_or_screen_check_required: '受信・画面確認が必要', fetch_failed: '取得失敗', markup_review_required: 'ページ構造の確認が必要'}})[source.status] || source.status,
      '取得した記載': source.evidence_text || '',
      '個別情報の確認': source.limitation || '',
      '確認日時': source.checked_at,
    }})), ['記事カテゴリ', '公式URL', '取得状態', '取得した記載', '個別情報の確認', '確認日時'], {{limit: 10}});
    const offers = provider.article_category_sources.flatMap(source => (source.listed_offers || []).map(offer => {{
      const detail = offer.detail_data || {{}};
      return {{
        '記事カテゴリ': source.article_category,
        '詳細URL': offer.detail_url,
        '公式の掲載内容': offer.evidence_text,
        '対象ブランド': detail.target_brand || '',
        '予約対象地域': detail.booking_regions || '',
        '出発地': detail.departure_area || '',
        '利用者条件': detail.eligible_users || '',
        '予約方法': detail.booking_channels || '',
        '予約期間': detail.booking_period || '',
        '出発/宿泊期間': detail.stay_period || '',
        'クーポンコード': (detail.coupon_codes || []).join(' / '),
        'パスワード': (detail.passwords || []).join(' / '),
        '割引の条件': (detail.discount_rules || []).join(' / '),
        '配布状況': offer.stock_status || '不明',
      }};
    }}));
    if (offers.length) {{
      const offerSection = document.createElement('div');
      offerSection.className = 'section';
      offerSection.innerHTML = '<h2>専用ページで取得したクーポン</h2><div class="note">通常一覧とは別の取得情報です。予約時の利用可否は公式ページで確認してください。</div>';
      container.appendChild(offerSection);
      renderGrid(offerSection, offers, Object.keys(offers[0]), {{limit: 10}});
    }}
  }}
  const recentSection = document.createElement('div');
  recentSection.className = 'section';
  recentSection.id = `${{provider.id}}-recent-changes`;
  recentSection.innerHTML = '<h2>過去1週間の変動比較</h2>';
  container.appendChild(recentSection);
  renderGrid(recentSection, provider.recent_logs || [], DATA.columns.recent_logs, {{
    dayFilter: true,
    dayFilterDates: DATA.recent_change_dates,
    defaultDay: DATA.recent_change_dates[0] ? DATA.recent_change_dates[0].label : 'all',
    limit: 50,
  }});
  const logSection = document.createElement('div');
  logSection.className = 'section';
  logSection.id = `${{provider.id}}-change-log`;
  logSection.innerHTML = '<h2>変動ログ</h2>';
  container.appendChild(logSection);
  renderGrid(logSection, provider.logs || [], DATA.columns.logs, {{
    limit: 50,
    emptyText: '表示できる変動ログはまだありません。',
  }});
}}

function shortDate(value) {{
  const match = String(value || '').match(/(\\d{{4}})-(\\d{{2}})-(\\d{{2}})/);
  return match ? `${{Number(match[2])}}/${{Number(match[3])}}` : '';
}}

function groupByProvider(items) {{
  const groups = new Map();
  items.forEach(item => {{
    if (!groups.has(item.provider)) groups.set(item.provider, []);
    groups.get(item.provider).push(item);
  }});
  return [...groups.entries()];
}}

function titleLink(title, url) {{
  if (!url) return escapeHtml(title);
  return `<a href="${{escapeHtml(url)}}" target="_blank" rel="noopener">${{escapeHtml(title)}}</a>`;
}}

function flashBadges(event) {{
  const badges = [];
  if (event.kind === 'new') {{
    badges.push(event.reappeared ? '<span class="badge back">前にもあったものが再登場</span>' : '<span class="badge first">初登場</span>');
    if (event['配布状況'] && event['配布状況'] !== '配布中') badges.push(`<span class="badge warn">${{escapeHtml(event['配布状況'])}}</span>`);
  }}
  if (event.kind === 'gone') {{
    if (event.still_listed) badges.push('<span class="badge back">今は掲載中</span>');
    else if (event.came_back) badges.push('<span class="badge back">その後に再登場</span>');
  }}
  if (event.flaps >= 3) badges.push(`<span class="badge warn">30日で出入り ${{escapeHtml(event.flaps)}} 回</span>`);
  return badges.join('');
}}

function flashCard(event) {{
  const regionLabel = event['予約対象地域'] || event.region || '';
  const meta = [
    event.discount || event['割引額'],
    regionLabel && regionLabel !== event['カテゴリ'] ? regionLabel : '',
    event['予約期間'] ? '予約 ' + event['予約期間'] : '',
    event['カテゴリ'],
  ].filter(Boolean).map(escapeHtml).join(' ・ ');
  return `<div class="fcard">
    <div class="fcard-title">${{titleLink(event.title, event['詳細URL'])}}</div>
    ${{meta ? `<div class="fcard-meta">${{meta}}</div>` : ''}}
    <div class="fcard-badges">${{flashBadges(event)}}</div>
  </div>`;
}}

function flashColumn(events, cls, heading, emptyText) {{
  const groups = groupByProvider(events).map(([provider, items]) => `
    <div class="flash-group">
      <div class="flash-group-name">${{escapeHtml(provider)}} ${{items.length}}件</div>
      ${{items.map(flashCard).join('')}}
    </div>`).join('');
  return `<div class="flash-col ${{cls}}"><h3>${{heading}}</h3>${{groups || `<div class="flash-empty">${{escapeHtml(emptyText)}}</div>`}}</div>`;
}}

function moveRow(event) {{
  const label = event.kind === 'ended' ? '<span class="badge warn">配布終了</span>' : '<span class="badge first">配布再開</span>';
  const demoted = event.demoted_from === 'gone'
    ? '記録では消失だが公式ページには掲載中'
    : (event.demoted_from === 'new' ? '記録では新規だが直近の公式データにあり' : '');
  const meta = [
    event['残り枚数'] ? '今の残り ' + event['残り枚数'] : '',
    demoted,
    event.flaps >= 3 ? `30日で出入り ${{event.flaps}} 回` : '',
  ].filter(Boolean).map(escapeHtml).join(' ・ ');
  return `<div class="move-row">
    <span>${{escapeHtml(event.provider)}}</span>
    <span>${{label}}</span>
    <span>${{titleLink(event.title, event['詳細URL'])}}</span>
    <span class="mv-meta">${{meta}}</span>
  </div>`;
}}

function renderFlash(container) {{
  const flash = DATA.flash || {{ events: [], freshness: [], hint_news: [], area_catalog: [] }};
  const days = DATA.recent_change_dates || [];
  let current = days[0] ? days[0].label : '';
  let queryText = '';
  let selectedArea = '';
  const areaCounts = new Map();
  (flash.events || []).forEach(ev => (ev.areas || []).forEach(a => areaCounts.set(a, (areaCounts.get(a) || 0) + 1)));
  (flash.hint_news || []).forEach(h => (h.areas || []).forEach(a => areaCounts.set(a, (areaCounts.get(a) || 0) + 1)));
  const areaCatalog = flash.area_catalog && flash.area_catalog.length
    ? flash.area_catalog
    : [...areaCounts.keys()].map(name => ({{ group: 'エリア', name }}));
  const areaGroups = new Map();
  areaCatalog.forEach(item => {{
    if (!areaGroups.has(item.group)) areaGroups.set(item.group, []);
    areaGroups.get(item.group).push(item.name);
  }});
  const areaOptionsHtml = [...areaGroups.entries()].map(([group, names]) =>
    `<optgroup label="${{escapeHtml(group)}}">${{names.map(name => `<option value="${{escapeHtml(name)}}">${{escapeHtml(name)}}（${{areaCounts.get(name) || 0}}）</option>`).join('')}}</optgroup>`
  ).join('');
  const chips = (flash.freshness || []).map(item => `<span class="fresh-chip ${{escapeHtml(item.state)}}"><b>${{escapeHtml(item.label)}}</b>${{escapeHtml(item.text)}}</span>`).join('');
  container.innerHTML = `
    <div class="section">
      <div class="flash-head"><h2>速報</h2><div class="day-tabs"></div></div>
      <div class="fresh-strip">${{chips}}</div>
      <div class="flash-filters">
        <label>地域名・キーワードで検索<input type="search" class="flash-search-input" placeholder="地域名・タイトル・会社名（例: 沖縄、北海道、熱海）"></label>
        <label>エリア・地域<select class="flash-area-select" aria-label="エリア・地域"><option value="">すべてのエリア</option>${{areaOptionsHtml}}</select></label>
        <button type="button" class="filter-btn flash-reset-btn">条件を戻す</button>
        <span class="flash-filter-note" aria-live="polite"></span>
      </div>
      <div class="flash-body"></div>
    </div>`;
  const dayTabs = container.querySelector('.day-tabs');
  const body = container.querySelector('.flash-body');
  const searchInput = container.querySelector('.flash-search-input');
  const areaSelect = container.querySelector('.flash-area-select');
  const resetBtn = container.querySelector('.flash-reset-btn');
  const filterNote = container.querySelector('.flash-filter-note');

  function matchesFilter(item) {{
    if (selectedArea && !(item.areas || []).includes(selectedArea)) return false;
    const tokens = queryText.normalize('NFKC').trim().toLowerCase().split(/\\s+/).filter(Boolean);
    if (!tokens.length) return true;
    const hay = [
      item.title,
      item.provider,
      item.discount,
      item['割引額'],
      item['カテゴリ'],
      item['予約対象地域'],
      item['表示地域'],
      item.region,
      (item.areas || []).join(' '),
      (item.region_terms || []).join(' '),
    ].join(' ').normalize('NFKC').toLowerCase();
    return tokens.every(token => hay.includes(token));
  }}

  function mainCount(label) {{
    return flash.events.filter(event => event.day === label && ['new', 'gone'].includes(event.kind) && matchesFilter(event)).length;
  }}

  function draw() {{
    const isFiltering = Boolean(selectedArea || queryText.trim());
    filterNote.textContent = isFiltering
      ? `絞り込み中: ${{[selectedArea, queryText.trim()].filter(Boolean).join(' / ')}}`
      : '';
    dayTabs.innerHTML = days.map(day => `
      <button type="button" class="day-tab${{day.label === current ? ' active' : ''}}" data-day="${{escapeHtml(day.label)}}">
        ${{escapeHtml(day.label)}}<span class="day-date">${{escapeHtml(shortDate(day.date))}}</span><span class="day-count">${{mainCount(day.label)}}</span>
      </button>`).join('');
    dayTabs.querySelectorAll('.day-tab').forEach(button => button.addEventListener('click', () => {{
      current = button.dataset.day;
      draw();
    }}));
    const day = days.find(item => item.label === current) || {{}};
    const events = flash.events.filter(event => event.day === current && matchesFilter(event));
    const added = events.filter(event => event.kind === 'new');
    const removed = events.filter(event => event.kind === 'gone');
    const moves = events.filter(event => ['ended', 'reopened'].includes(event.kind));
    const hints = (flash.hint_news || []).filter(hint => hint.date === day.date && matchesFilter(hint));
    const emptyNew = isFiltering ? '条件に合う新着クーポンはありません。' : 'この日に新しく出たクーポンはありません。';
    const emptyGone = isFiltering ? '条件に合う終了クーポンはありません。' : 'この日に消えたクーポンはありません。';
    body.innerHTML = `
      <div class="flash-counts">
        <div class="flash-count new"><div class="num">${{added.length}}</div><div class="lbl">新しく出たクーポン</div></div>
        <div class="flash-count gone"><div class="num">${{removed.length}}</div><div class="lbl">消えたクーポン</div></div>
        <div class="flash-count move"><div class="num">${{moves.length}}</div><div class="lbl">在庫の出入り（終了・再開）</div></div>
        <div class="flash-count hint"><div class="num">${{hints.length}}</div><div class="lbl">Xなどで見つけた未確認の新着</div></div>
      </div>
      <div class="flash-grid">
        ${{flashColumn(added, 'new', '新しく出たクーポン', emptyNew)}}
        ${{flashColumn(removed, 'gone', '消えたクーポン', emptyGone)}}
      </div>
      <details class="flash-more">
        <summary>在庫の出入り（配布終了・再開） ${{moves.length}}件</summary>
        <div class="note">一覧には残ったまま、配布枚数が尽きて「終了」になった、または補充されて「再開」したものです。JTBは上限に達すると終了になり、予告なく追加配布されることがあります。JTB国内は公式の在庫データで残り枚数を確かめています。JTBは公式ページに載り続けている間の終了・再開を「新しく出た」「消えた」には数えず、この欄だけに出します。</div>
        ${{moves.map(moveRow).join('') || '<div class="flash-empty">該当する在庫の出入りはありません。</div>'}}
      </details>
      <details class="flash-more">
        <summary>Xなどで見つけた未確認の新着 ${{hints.length}}件</summary>
        <div class="note">Grokが見つけた候補で、公式ページでは確かめていません。記事に使う前に公式ページで確かめます。</div>
        ${{hints.map(hint => `<div class="move-row"><span>${{escapeHtml(hint.provider)}}</span><span><span class="badge hint">${{escapeHtml(hint.kind || '候補')}}</span></span><span>${{titleLink(hint.title, hint.url)}}</span><span class="mv-meta">${{escapeHtml(hint.discount || '')}}</span></div>`).join('') || '<div class="flash-empty">該当する未確認の新着はありません。</div>'}}
      </details>`;
  }}

  searchInput.addEventListener('input', () => {{
    queryText = searchInput.value;
    draw();
  }});
  areaSelect.addEventListener('change', () => {{
    selectedArea = areaSelect.value;
    draw();
  }});
  resetBtn.addEventListener('click', () => {{
    queryText = '';
    selectedArea = '';
    searchInput.value = '';
    areaSelect.value = '';
    draw();
  }});
  draw();
}}

function renderCampaigns(container) {{
  const items = (DATA.flash && DATA.flash.campaigns) || [];
  const kinds = [...new Set(items.map(item => item.kind).filter(Boolean))];
  let source = 'all';
  let kind = 'all';
  container.innerHTML = `
    <div class="section">
      <h2>キャンペーン・セール</h2>
      <div class="note">クーポン以外のセール・キャンペーン・ポイント・会員特典です。「公式で確認済み」は公式ページから取った情報、「未確認」はGrokがXやWebで見つけた候補です。未確認のものは、公式ページで確かめてから記事に使います。期間が過ぎたものは除外済み。今入っているのは、じゃらん・Trip.comなどの公式取得分、一休・Yahoo!トラベルの代表ページ（本人が開いたページから読んだセールの日程と航空券付きパックの券）、Grokの候補です。</div>
      <div class="camp-toolbar"></div>
      <div class="camp-grid"></div>
    </div>`;
  const toolbar = container.querySelector('.camp-toolbar');
  const grid = container.querySelector('.camp-grid');

  function card(item) {{
    const sourceBadge = item.source === 'official'
      ? '<span class="badge official">公式で確認済み</span>'
      : '<span class="badge hint">未確認（Grok）</span>';
    const asOf = item.as_of ? (item.source === 'official' ? 'データ日 ' : '見つけた日 ') + shortDate(item.as_of) : '';
    return `<div class="camp-card">
      <div class="fcard-badges">${{sourceBadge}}<span class="badge">${{escapeHtml(item.kind || '')}}</span><span class="badge">${{escapeHtml(item.provider)}}</span>${{item.stale ? '<span class="badge warn">2週間以上前の情報</span>' : ''}}</div>
      <div class="fcard-title">${{titleLink(item.title, item.url)}}</div>
      ${{item.discount ? `<div class="fcard-meta">${{escapeHtml(item.discount)}}</div>` : ''}}
      ${{item.period ? `<div class="fcard-meta">期間: ${{escapeHtml(item.period)}}</div>` : ''}}
      ${{asOf ? `<div class="fcard-meta">${{escapeHtml(asOf)}}</div>` : ''}}
      ${{item.evidence ? `<details><summary>根拠</summary>${{escapeHtml(item.evidence)}}</details>` : ''}}
    </div>`;
  }}

  function draw() {{
    const button = (group, value, label, active) => `<button type="button" class="filter-btn${{active ? ' active' : ''}}" data-group="${{group}}" data-value="${{escapeHtml(value)}}">${{escapeHtml(label)}}</button>`;
    const count = predicate => items.filter(predicate).length;
    toolbar.innerHTML = [
      button('source', 'all', `すべて ${{items.length}}`, source === 'all'),
      button('source', 'official', `公式で確認済み ${{count(item => item.source === 'official')}}`, source === 'official'),
      button('source', 'hint', `未確認 ${{count(item => item.source === 'hint')}}`, source === 'hint'),
      '<span class="tab-sep"></span>',
      button('kind', 'all', '種類すべて', kind === 'all'),
      ...kinds.map(value => button('kind', value, value, kind === value)),
    ].join('');
    toolbar.querySelectorAll('.filter-btn').forEach(element => element.addEventListener('click', () => {{
      if (element.dataset.group === 'source') source = element.dataset.value;
      else kind = element.dataset.value;
      draw();
    }}));
    const shown = items
      .filter(item => source === 'all' || item.source === source)
      .filter(item => kind === 'all' || item.kind === kind)
      .sort((a, b) => (a.source === b.source ? String(b.as_of).localeCompare(String(a.as_of)) : a.source === 'official' ? -1 : 1));
    grid.innerHTML = shown.map(card).join('') || '<div class="empty">該当するキャンペーン・セールはありません。</div>';
  }}
  draw();
}}

{(ROOT / "templates/deal_catalog.js").read_text(encoding="utf-8")}
{(ROOT / "templates/coupon_article_updates.js").read_text(encoding="utf-8")}

const TAB_RENDERERS = {{}};
const RENDERED_TABS = new Set();

function activate(tabId) {{
  if (!TAB_RENDERERS[tabId]) tabId = 'flash';
  document.querySelectorAll('.tab').forEach(tab => tab.classList.toggle('active', tab.dataset.tab === tabId));
  document.querySelectorAll('.tab-content').forEach(content => content.classList.toggle('active', content.id === tabId));
  const more = document.querySelector('.tab-more');
  if (more) {{
    const isMore = [...more.options].some(option => option.value === tabId);
    more.value = isMore ? tabId : '';
    more.classList.toggle('active', isMore);
  }}
  if (!RENDERED_TABS.has(tabId)) {{
    RENDERED_TABS.add(tabId);
    TAB_RENDERERS[tabId](document.getElementById(tabId));
  }} else {{
    retryFailedGrids(document.getElementById(tabId));
  }}
  if (location.hash !== '#' + tabId) history.replaceState(null, '', '#' + tabId);
}}

function init() {{
  const tabs = document.getElementById('tabs');
  const contents = document.getElementById('contents');
  function addContent(id, render) {{
    const content = document.createElement('div');
    content.id = id;
    content.className = 'tab-content';
    contents.appendChild(content);
    TAB_RENDERERS[id] = render;
  }}
  function addTab(id, label, render, extraClass = '') {{
    const tab = document.createElement('button');
    tab.className = ('tab ' + extraClass).trim();
    tab.dataset.tab = id;
    tab.innerHTML = label;
    tab.addEventListener('click', () => activate(id));
    tabs.appendChild(tab);
    addContent(id, render);
  }}
  const providerLabel = provider => `${{escapeHtml(provider.label)}} <span class="tab-count">${{escapeHtml(provider.tab_count_label ?? provider.count_label ?? provider.rows.length)}}</span>`;
  addTab('flash', 'お得情報一覧', renderDealCatalog, 'tab-main');
  addTab('coupon-updates', 'クーポン記事の更新', renderCouponArticleUpdates, 'tab-main');
  addTab('changes', '速報', renderFlash, 'tab-main');
  addTab('campaigns', `キャンペーン・セール <span class="tab-count">${{((DATA.flash && DATA.flash.campaigns) || []).length}}</span>`, renderCampaigns, 'tab-main');
  addTab('summary', '全社サマリー', renderSummary);
  const separator = document.createElement('span');
  separator.className = 'tab-sep';
  tabs.appendChild(separator);
  DATA.providers.filter(provider => !provider.on_demand).forEach(provider => {{
    addTab(provider.id, providerLabel(provider), content => renderProvider(content, provider));
  }});
  const others = DATA.providers.filter(provider => provider.on_demand);
  if (others.length) {{
    const select = document.createElement('select');
    select.className = 'tab-more';
    select.innerHTML = `<option value="">その他の会社（${{others.length}}社）</option>` +
      others.map(provider => `<option value="${{escapeHtml(provider.id)}}">${{escapeHtml(provider.label)}}（${{escapeHtml(provider.tab_count_label ?? provider.count_label ?? provider.rows.length)}}）</option>`).join('');
    select.addEventListener('change', () => {{ if (select.value) activate(select.value); }});
    tabs.appendChild(select);
    others.forEach(provider => addContent(provider.id, content => renderProvider(content, provider)));
  }}
  activate(decodeURIComponent(location.hash.slice(1)) || 'flash');
  window.addEventListener('hashchange', () => activate(decodeURIComponent(location.hash.slice(1))));
}}

init();
</script>
</body>
</html>"""


def validate_dashboard_json_contract(data: dict[str, Any]) -> None:
    """更新処理が必要とする機械向けJSONの最低契約を検証する。"""
    if data.get("schema_version") != DASHBOARD_SCHEMA_VERSION:
        raise ValueError("dashboard schema_version is missing or unsupported")
    if not isinstance(data.get("generated_at"), str) or not data["generated_at"]:
        raise ValueError("dashboard generated_at is missing")
    providers = data.get("providers")
    if not isinstance(providers, list):
        raise ValueError("dashboard providers must be a list")
    for provider in providers:
        if not isinstance(provider, dict) or not provider.get("id"):
            raise ValueError("dashboard provider id is missing")
        sla_hours = provider.get("freshness_sla_hours")
        if not isinstance(sla_hours, int) or sla_hours <= 0:
            raise ValueError(f"invalid freshness SLA: {provider.get('id')}")
        if not isinstance(provider.get("check_status"), dict):
            raise ValueError(f"check_status is missing: {provider['id']}")
        if not isinstance(provider.get("rows"), list):
            raise ValueError(f"rows must be a list: {provider['id']}")


def write_dashboard_outputs(
    data: dict[str, Any], out_dir: Path
) -> tuple[Path, Path]:
    """同じ監視データから人向けHTMLと機械向けJSONを生成する。"""
    validate_dashboard_json_contract(data)
    out_dir.mkdir(exist_ok=True)
    html_file = out_dir / "index.html"
    json_file = out_dir / "latest.json"
    html_file.write_text(generate_html(data), encoding="utf-8")
    json_file.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    return html_file, json_file


def main() -> None:
    print("dashboard build")
    data = build_dashboard_data()
    out_dir = ROOT / "dashboard"
    html_file, json_file = write_dashboard_outputs(data, out_dir)
    # 台帳（名簿と会社別の小さなデータ）。失敗しても画面の生成は止めない。
    # 台帳が古いままかどうかは、名簿の source_generated_at で見分けられる。
    try:
        from ledger_export import write_ledger

        ledger_index = write_ledger(data, out_dir / "ledger")
        print(f"- ledger: {ledger_index.relative_to(ROOT)}")
    except Exception as error:  # noqa: BLE001
        print(f"- ledger: FAILED ({error})")

    provider_count = len(data["providers"])
    provider_with_data = sum(1 for provider in data["providers"] if provider["rows"])
    coupon_count = sum(len(provider["rows"]) for provider in data["providers"])
    print(f"- providers: {provider_count}")
    print(f"- providers_with_data: {provider_with_data}")
    print(f"- coupons: {coupon_count}")
    print(f"- html: {html_file.relative_to(ROOT)}")
    print(f"- json: {json_file.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
