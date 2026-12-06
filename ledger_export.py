"""クーポン台帳の出力（名簿1枚＋会社別の小さなデータ）。

ダッシュボードの機械向けJSON（dashboard/latest.json）を読み、次を書き出す。

    dashboard/ledger/index.json            会社の名簿（全社・段・許容時間・点検漏れ）
    dashboard/ledger/providers/<id>.json   会社ごとの券（台帳の状態つき）

台帳の状態は「配布中」「配布終了」「未確認」の3つ。
「配布中」「配布終了」を名乗れるのは、出どころが公式で、公式を見た時刻が
段ごとの許容時間の内にある券だけ。それ以外は理由つきで「未確認」にする。

既存の「配布状況」の列とダッシュボードの画面は変えない。

    python3 ledger_export.py                       # dashboard/latest.json から作る
    python3 ledger_export.py --now 2026-12-02T00:00:00+09:00   # 時刻を進めた試し
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
TIERS_PATH = ROOT / "config" / "ledger_tiers.json"
JST = timezone(timedelta(hours=9))
LEDGER_SCHEMA_VERSION = 1

ACTIVE = "配布中"
ENDED = "配布終了"
SOLD_OUT = "期間内の品切れ"
UNCONFIRMED = "未確認"

# 未確認の理由（1つだけ付ける）
REASON_COPY = "写し"            # 記事の写し・手作業の台帳が出どころ
REASON_PENDING = "判定待ち"      # 公式は取得したが、中身の判定が済んでいない
REASON_NO_TIME = "確認時刻なし"  # 公式を見た時刻が分からない
REASON_STALE = "古い"            # 許容時間を過ぎた
REASON_PAUSED = "休止"           # 調べない段の会社

NON_OFFICIAL_SOURCES = {"article_snapshot", "manual_master"}
STALLED_STATUSES = {"audit_pending", "baseline_pending"}
CONFIRMING_STATUSES = {"success", "unchanged"}
ENDED_LABELS = {"配布終了", "上限到達"}
PENDING_LABELS = {"要確認"}

_FULL_DATE = re.compile(r"(\d{4})\s*[/\-.年]\s*(\d{1,2})\s*[/\-.月]\s*(\d{1,2})\s*日?")
_SHORT_DATE = re.compile(r"(?<![\d/\-.])(\d{1,2})\s*[/月]\s*(\d{1,2})\s*日?(?![\d/])")
_TIME = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})")
_RANGE_MARK = re.compile(r"[～〜~－—–]|\s-\s|から|まで")


def load_tiers(path: Path = TIERS_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def tier_by_provider(tiers: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """会社ID → 段。同じ会社が2つの段にあれば止める。"""
    mapping: dict[str, dict[str, Any]] = {}
    for tier in tiers["tiers"]:
        for provider_id in tier["provider_ids"]:
            if provider_id in mapping:
                raise ValueError(f"会社が2つの段に入っています: {provider_id}")
            mapping[provider_id] = tier
    return mapping


def parse_timestamp(value: Any) -> datetime | None:
    """ISO形式の時刻か「YYYY-MM-DD」を読む。日付だけなら、その日の終わりに見た物として数える。"""
    text = str(value or "").strip()
    if not text:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        day = date.fromisoformat(text)
        return datetime.combine(day, time(23, 59), tzinfo=JST)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=JST)
    return parsed.astimezone(JST)


def parse_period_end(text: Any) -> dict[str, str]:
    """予約期間の文字から、終わりの日と時刻を読む。読めなければ空で返す。

    返す値: {"end_date": "YYYY-MM-DD", "end_time": "HH:MM" か ""}
    年が書かれていない終わりの日は、始まりの年から補う。始まりも無ければ読まない。
    """
    raw = str(text or "").strip()
    empty = {"end_date": "", "end_time": ""}
    if not raw:
        return empty
    fulls = list(_FULL_DATE.finditer(raw))
    if not fulls:
        return empty
    last = fulls[-1]
    year, month, day = int(last.group(1)), int(last.group(2)), int(last.group(3))
    tail_start = last.end()
    # 「2026/10/7～12/15」のように、後ろの日付に年が無い書き方
    after = raw[tail_start:]
    short = None
    if _RANGE_MARK.search(after):
        short = _SHORT_DATE.search(after)
    if short:
        end_month, end_day = int(short.group(1)), int(short.group(2))
        end_year = year + 1 if end_month < month else year
        year, month, day = end_year, end_month, end_day
        tail_start = last.end() + short.end()
    elif len(fulls) == 1:
        # 日付が1つだけの時は、それが「終わり」だと分かる書き方に限る
        before = raw[: last.start()]
        is_end = bool(_RANGE_MARK.search(before)) or "まで" in after
        is_start_only = not is_end and bool(_RANGE_MARK.search(after))
        if is_start_only or not is_end:
            return empty
    try:
        end_day_value = date(year, month, day)
    except ValueError:
        return empty
    end_time = ""
    time_match = _TIME.search(raw[tail_start:])
    if time_match:
        hour, minute = int(time_match.group(1)), int(time_match.group(2))
        if hour == 24 and minute == 0:
            end_time = ""  # 24:00 は「その日の終わり」と同じ
        elif 0 <= hour <= 23 and 0 <= minute <= 59:
            end_time = f"{hour:02d}:{minute:02d}"
    return {"end_date": end_day_value.isoformat(), "end_time": end_time}


def period_has_passed(end: dict[str, str], now: datetime) -> bool:
    """終わりの時刻を過ぎたか。時刻が無ければ、その日の24時まで配布中。"""
    if not end.get("end_date"):
        return False
    day = date.fromisoformat(end["end_date"])
    if end.get("end_time"):
        hour, minute = (int(part) for part in end["end_time"].split(":"))
        # 「9:59まで」は 9:59 の1分が終わるまで使える
        limit = datetime.combine(day, time(hour, minute), tzinfo=JST) + timedelta(minutes=1)
    else:
        limit = datetime.combine(day + timedelta(days=1), time(0, 0), tzinfo=JST)
    return now >= limit


def provider_confirmed_at(provider: dict[str, Any]) -> datetime | None:
    """会社の券を、公式でいつ確かめたと言えるか。

    取得して判定まで済んだ回（success・unchanged）は、取得の時刻を使う。
    取得だけ済んで判定が待ちの回は、券の中身は前の判定のままなので、データの日付を使う。
    取得の後で判定が済んだ回（変化なしの判定を含む）は、取得の時刻を使う（official_judged_at）。
    """
    check = provider.get("check_status") or {}
    data_time = parse_timestamp(provider.get("data_date"))
    fetched = parse_timestamp(provider.get("official_fetched_at"))
    candidates = [data_time]
    if check.get("status") in CONFIRMING_STATUSES:
        candidates.append(fetched)
    # 取得の後で判定が済み、判定した中身が最後に取得した中身と同じなら、その取得の時刻を使う
    candidates.append(parse_timestamp(provider.get("official_judged_at")))
    known = [value for value in candidates if value is not None]
    return max(known) if known else None


def classify_row(
    row: dict[str, Any],
    provider: dict[str, Any],
    tier: dict[str, Any],
    now: datetime,
) -> dict[str, str]:
    """券1件の台帳の状態を決める。"""
    end = parse_period_end(row.get("予約期間"))
    row_time = parse_timestamp(row.get("公式確認時刻"))
    provider_time = provider_confirmed_at(provider)
    known = [value for value in (row_time, provider_time) if value is not None]
    confirmed = max(known) if known else None
    result = {
        "台帳の状態": UNCONFIRMED,
        "未確認の理由": "",
        "確認時刻": confirmed.isoformat(timespec="minutes") if confirmed else "",
        "終わりの日": end["end_date"],
        "終わりの時刻": end["end_time"],
        "品切れ": "",
    }
    source = str(row.get("データ元") or "")
    original = str(row.get("配布状況") or "")
    allowed = tier.get("allowed_hours")

    if source in NON_OFFICIAL_SOURCES or provider.get("legacy_used"):
        result["未確認の理由"] = REASON_COPY
    elif allowed is None:
        result["未確認の理由"] = REASON_PAUSED
    elif original in PENDING_LABELS and not period_has_passed(end, now):
        # 期間が過ぎた「要確認」は下の決まりで配布終了にする（終了は期間切れで決める）。
        # 期間内・期間が読めない「要確認」だけを、判定待ちとして未確認に残す。
        result["未確認の理由"] = REASON_PENDING
    elif confirmed is None:
        result["未確認の理由"] = REASON_NO_TIME
    elif (now - confirmed) > timedelta(hours=allowed):
        result["未確認の理由"] = REASON_STALE
    elif period_has_passed(end, now):
        result["台帳の状態"] = ENDED
    elif original in ENDED_LABELS and end["end_date"]:
        # 期間内の品切れは終了にしない（2026-12-01 本人「品切れは終了しないにします」）。
        # 配布中のまま出し、印を付ける。元の「配布状況」の列は変えない。
        result["台帳の状態"] = ACTIVE
        result["品切れ"] = SOLD_OUT
    elif original in ENDED_LABELS:
        result["台帳の状態"] = ENDED  # 期間が読めない終了は、品切れか分からないので終了のまま
    else:
        result["台帳の状態"] = ACTIVE
    return result


def provider_alerts(
    provider: dict[str, Any],
    tier: dict[str, Any],
    now: datetime,
    stalled_after_hours: int,
) -> list[dict[str, str]]:
    """会社の点検漏れ。画面とお知らせに出す。"""
    allowed = tier.get("allowed_hours")
    if allowed is None:
        return []
    alerts: list[dict[str, str]] = []
    check = provider.get("check_status") or {}
    status = str(check.get("status") or "")
    fetched = parse_timestamp(provider.get("official_fetched_at"))
    confirmed = provider_confirmed_at(provider)

    if status == "error" or int(check.get("failed_source_count") or 0) > 0:
        alerts.append({
            "種類": "取得の失敗",
            "いつから": fetched.date().isoformat() if fetched else "",
            "内容": str(check.get("error") or "公式ページの取得に失敗したページがあります"),
        })
    if status in STALLED_STATUSES and fetched and (now - fetched) > timedelta(hours=stalled_after_hours):
        alerts.append({
            "種類": "判定の止まり",
            "いつから": fetched.date().isoformat(),
            "内容": "公式ページは取得済みですが、中身の判定が済んでいません",
        })
    if confirmed is None:
        alerts.append({"種類": "確認時刻なし", "いつから": "", "内容": "公式を見た時刻の記録がありません"})
    elif (now - confirmed) > timedelta(hours=allowed):
        days = (now - confirmed).days
        alerts.append({
            "種類": "許容時間の超過",
            "いつから": confirmed.date().isoformat(),
            "内容": f"最後に確かめてから{days}日たっています（許容は{allowed}時間）",
        })
    waiting = sum(
        1 for row in provider.get("rows", [])
        if str(row.get("配布状況") or "") in PENDING_LABELS
        and not period_has_passed(parse_period_end(row.get("予約期間")), now)
    )
    if waiting:
        alerts.append({
            "種類": "判定待ちの券",
            "いつから": "",
            "内容": f"配布中か終了かが決まっていない券が{waiting}件あります",
        })
    copies = sum(
        1 for row in provider.get("rows", [])
        if str(row.get("データ元") or "") in NON_OFFICIAL_SOURCES
    )
    if copies or provider.get("legacy_used"):
        alerts.append({
            "種類": "写しのデータ",
            "いつから": str(provider.get("data_date") or ""),
            "内容": "記事の写し・手作業の台帳が出どころの券があります（公式の確認ではありません）",
        })
    return alerts


_START_MARK = re.compile(r"[～〜~－—–]|\s-\s|から")
# 日を書かない予定の書き方（「2027年1〜2月の5日、15日、25日」）。最初の月と、続く「の◯日」を読む
_MONTH_START = re.compile(r"^(\d{4})\s*年\s*(\d{1,2})\s*(?:[～〜~－—–-]\s*\d{1,2}\s*)?月(?:\s*の\s*(\d{1,2})\s*日)?")


def parse_period_start(text: Any) -> str:
    """期間の文字から始まりの日を読む。最初の日付のすぐ後ろ（20字の内）に「〜」「から」がある時だけ。

    セールは先の回まで並ぶので、照合で「開催前」を載せ漏れに数えないために使う（2026-12-06）。
    「2026/12/27 24時まで」のような終わりだけの書き方は、始まりと読まない。
    """
    raw = str(text or "").strip()
    first = _FULL_DATE.search(raw)
    if not first or not _START_MARK.search(raw[first.end():first.end() + 20]):
        return _month_start(raw)
    try:
        return date(int(first.group(1)), int(first.group(2)), int(first.group(3))).isoformat()
    except ValueError:
        return ""


def _month_start(raw: str) -> str:
    """「2027年1〜2月の5日、…」のように日付を月で書いた予定から、最初の回の日を読む。

    「の◯日」が無ければ月の1日とする（開催前かどうかの判定に使うので、早めに倒す）。
    「2027年1月まで」のような終わりだけの書き方は、始まりと読まない（2026-12-06 本人「来年の日付のセール2件も直して」）。
    """
    match = _MONTH_START.match(raw)
    rest = raw[match.end():].lstrip() if match else ""
    # 「2027年1月31日まで」のように日まで書いた終わりの日は、ここで読まない
    if not match or rest.startswith(("まで", "末")) or (not match.group(3) and rest[:1].isdigit()):
        return ""
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3) or 1)).isoformat()
    except ValueError:
        return ""


def campaign_rows(dashboard: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """ダッシュボードのセール欄（flash.campaigns）を、会社ごとに分ける。

    セール・航空券付きパックの券・初回限定など、券の一覧（rows）に入らない行。
    一休・Yahoo!トラベルの記事の主な節がこれを受け持つため、台帳でも照らせるようにする（2026-12-06 本人「改修して」）。
    同じ会社・同じ種類で、題名がかなの表記違いだけの行（「スぺシャル」と「スペシャル」など）は1行にまとめる。
    残すのは、カタカナ語の中にひらがなが混ざっていない方の行（2026-12-06 本人「表記違いのスぺシャルも直して」）。
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    seen: dict[tuple[str, str, str], int] = {}
    for item in (dashboard.get("flash") or {}).get("campaigns") or []:
        provider_id = str(item.get("provider_id") or "")
        if not provider_id:
            continue
        rows = grouped.setdefault(provider_id, [])
        key = (provider_id, str(item.get("kind") or ""), campaign_title_key(item.get("title")))
        if key in seen:
            index = seen[key]
            if mixed_kana_count(item.get("title")) < mixed_kana_count(rows[index].get("title")):
                rows[index] = item
            continue
        seen[key] = len(rows)
        rows.append(item)
    return grouped


def _to_katakana(text: str) -> str:
    return "".join(chr(ord(ch) + 0x60) if "ぁ" <= ch <= "ゖ" else ch for ch in text)


def campaign_title_key(title: Any) -> str:
    """表記違いをそろえた題名。幅・空白・ひらがなとカタカナの違いを無視する。"""
    text = unicodedata.normalize("NFKC", str(title or ""))
    return re.sub(r"\s+", "", _to_katakana(text))


def _is_katakana(ch: str) -> bool:
    return "ァ" <= ch <= "ヺ" or ch == "ー"


def mixed_kana_count(title: Any) -> int:
    """カタカナ語の中に混ざったひらがなの数（「スぺシャル」の「ぺ」なら1）。"""
    text = str(title or "")
    count = 0
    for i, ch in enumerate(text):
        if "ぁ" <= ch <= "ゖ":
            left = text[i - 1] if i > 0 else ""
            right = text[i + 1] if i + 1 < len(text) else ""
            if (left and _is_katakana(left)) or (right and _is_katakana(right) and right != "ー"):
                count += 1
    return count


def campaign_id(provider_id: str, item: dict[str, Any]) -> str:
    """種類・題名・ページが同じなら同じ番号。期間が変わっても番号は変えない。"""
    key = "|".join(str(item.get(name) or "") for name in ("kind", "title", "url"))
    return f"{provider_id}-camp-{hashlib.sha1(key.encode('utf-8')).hexdigest()[:10]}"


def classify_campaign(
    item: dict[str, Any],
    tier: dict[str, Any],
    now: datetime,
) -> dict[str, str]:
    """セール欄の1行の台帳の状態を決める。券と同じく、公式で許容時間の内に見た行だけが配布中・配布終了を名乗れる。"""
    end = parse_period_end(item.get("period"))
    seen = parse_timestamp(item.get("as_of"))
    result = {
        "台帳の状態": UNCONFIRMED,
        "未確認の理由": "",
        "確認時刻": seen.isoformat(timespec="minutes") if seen else "",
        "始まりの日": parse_period_start(item.get("period")),
        "終わりの日": end["end_date"],
        "終わりの時刻": end["end_time"],
    }
    allowed = tier.get("allowed_hours")
    if str(item.get("source") or "") != "official":
        result["未確認の理由"] = REASON_COPY
    elif allowed is None:
        result["未確認の理由"] = REASON_PAUSED
    elif seen is None:
        result["未確認の理由"] = REASON_NO_TIME
    elif item.get("stale") or (now - seen) > timedelta(hours=allowed):
        result["未確認の理由"] = REASON_STALE
    elif period_has_passed(end, now):
        result["台帳の状態"] = ENDED
    else:
        result["台帳の状態"] = ACTIVE
    return result


def build_campaign_rows(
    provider_id: str,
    items: list[dict[str, Any]],
    tier: dict[str, Any],
    now: datetime,
) -> list[dict[str, Any]]:
    rows = []
    for item in items:
        verdict = classify_campaign(item, tier, now)
        merged = {
            "ID": campaign_id(provider_id, item),
            "タイトル": item.get("title") or "",
            "カテゴリ": item.get("kind") or "",
            "割引額": item.get("discount") or "",
            "予約期間": item.get("period") or "",
            "詳細URL": item.get("url") or "",
            "根拠": item.get("evidence") or "",
            "データ元": item.get("source") or "",
        }
        merged = {key: value for key, value in merged.items() if value}
        merged.update({key: value for key, value in verdict.items() if value != ""})
        merged["台帳の状態"] = verdict["台帳の状態"]
        rows.append(merged)
    return rows


def build_ledger(
    dashboard: dict[str, Any],
    tiers: dict[str, Any],
    now: datetime | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """名簿と、会社別のデータを作る。"""
    now = now or datetime.now(JST)
    tier_map = tier_by_provider(tiers)
    stalled_after = int(tiers.get("stalled_after_hours", 24))
    site_add = tiers.get("site_targets_add") or {}

    missing = [p["id"] for p in dashboard["providers"] if p["id"] not in tier_map]
    if missing:
        raise ValueError(f"段が決まっていない会社があります: {', '.join(missing)}")

    campaigns = campaign_rows(dashboard)
    roster: list[dict[str, Any]] = []
    files: dict[str, dict[str, Any]] = {}
    totals = {ACTIVE: 0, ENDED: 0, UNCONFIRMED: 0}
    for provider in dashboard["providers"]:
        tier = tier_map[provider["id"]]
        counts = {ACTIVE: 0, ENDED: 0, UNCONFIRMED: 0}
        reasons: dict[str, int] = {}
        rows_out = []
        sold_out = 0  # 配布中のうち、期間内の品切れの件数
        for row in provider.get("rows", []):
            verdict = classify_row(row, provider, tier, now)
            counts[verdict["台帳の状態"]] += 1
            sold_out += 1 if verdict["品切れ"] else 0
            if verdict["未確認の理由"]:
                reasons[verdict["未確認の理由"]] = reasons.get(verdict["未確認の理由"], 0) + 1
            merged = {key: value for key, value in row.items() if value not in ("", None, [], {})}
            merged.update({key: value for key, value in verdict.items() if value != ""})
            merged["台帳の状態"] = verdict["台帳の状態"]
            rows_out.append(merged)
        for key in totals:
            totals[key] += counts[key]

        alerts = provider_alerts(provider, tier, now, stalled_after)
        confirmed = provider_confirmed_at(provider)
        targets = list(provider.get("site_targets") or [])
        for extra in site_add.get(provider["id"], []):
            if extra not in targets:
                targets.append(extra)
        if tier.get("allowed_hours") is None:
            health = "休止"
        elif alerts:
            health = "点検漏れ"
        else:
            health = "正常"
        entry = {
            "id": provider["id"],
            "会社": provider["label"],
            "段": tier["label"],
            "調べる頻度": tier["cadence_label"],
            "許容時間": tier.get("allowed_hours"),
            "対象サイト": targets,
            "状態": health,
            "最後に確かめた時刻": confirmed.isoformat(timespec="minutes") if confirmed else "",
            "公式を取得した時刻": str(provider.get("official_fetched_at") or ""),
            "データの日付": str(provider.get("data_date") or ""),
            "点検漏れ": alerts,
            "件数": counts,
            "未確認の内訳": reasons,
            "品切れの件数": sold_out,
            "データ": f"providers/{provider['id']}.json",
        }
        campaign_out = build_campaign_rows(provider["id"], campaigns.get(provider["id"], []), tier, now)
        if campaign_out:
            # 券の件数（件数）とは分けて数える。既存の照合と画面の数字を変えないため
            campaign_counts = {ACTIVE: 0, ENDED: 0, UNCONFIRMED: 0}
            for item in campaign_out:
                campaign_counts[item["台帳の状態"]] += 1
            entry["セール欄の件数"] = campaign_counts
        roster.append(entry)
        files[provider["id"]] = {
            "schema_version": LEDGER_SCHEMA_VERSION,
            "generated_at": now.isoformat(timespec="minutes"),
            "source_generated_at": dashboard.get("generated_at", ""),
            **{key: entry[key] for key in entry if key != "データ"},
            "券": rows_out,
        }
        if campaign_out:
            files[provider["id"]]["セール欄"] = campaign_out

    index = {
        "schema_version": LEDGER_SCHEMA_VERSION,
        "generated_at": now.isoformat(timespec="minutes"),
        "source_generated_at": dashboard.get("generated_at", ""),
        "読み方": (
            "会社は必ずこの名簿から探す。券の中身は「データ」のファイルを開く。"
            "「台帳の状態」が未確認の券は、公式で確かめた物として扱わない。"
            "source_generated_at がダッシュボードの generated_at と違う時は、この台帳は古い。"
        ),
        "会社の数": len(roster),
        "件数": totals,
        "点検漏れの会社": [entry["id"] for entry in roster if entry["状態"] == "点検漏れ"],
        "段": [
            {
                "id": tier["id"],
                "名前": tier["label"],
                "調べる頻度": tier["cadence_label"],
                "許容時間": tier.get("allowed_hours"),
                "会社の数": len(tier["provider_ids"]),
            }
            for tier in tiers["tiers"]
        ],
        "会社": roster,
    }
    return index, files


def write_ledger(
    dashboard: dict[str, Any],
    out_dir: Path,
    tiers: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> Path:
    """台帳を書き出し、名簿のパスを返す。消えた会社のファイルは残さない。"""
    index, files = build_ledger(dashboard, tiers or load_tiers(), now)
    provider_dir = out_dir / "providers"
    provider_dir.mkdir(parents=True, exist_ok=True)
    for stale in provider_dir.glob("*.json"):
        if stale.stem not in files:
            stale.unlink()
    for provider_id, payload in files.items():
        (provider_dir / f"{provider_id}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
    index_path = out_dir / "index.json"
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return index_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="クーポン台帳（名簿と会社別データ）を書き出す")
    parser.add_argument("--input", default=str(ROOT / "dashboard" / "latest.json"))
    parser.add_argument("--out", default=str(ROOT / "dashboard" / "ledger"))
    parser.add_argument("--now", default="", help="時刻を進めた試し用（ISO形式）")
    args = parser.parse_args(argv)

    dashboard = json.loads(Path(args.input).read_text(encoding="utf-8"))
    now = parse_timestamp(args.now) if args.now else None
    index_path = write_ledger(dashboard, Path(args.out), now=now)
    index = json.loads(index_path.read_text(encoding="utf-8"))
    print("ledger build")
    print(f"- 会社: {index['会社の数']}")
    print(f"- 件数: {index['件数']}")
    print(f"- 点検漏れの会社: {len(index['点検漏れの会社'])}")
    print(f"- 名簿: {index_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
