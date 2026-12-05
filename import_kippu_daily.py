"""朝の収集が公式で確かめた割引きっぷを、一覧（ダッシュボード）の4つの置き場へ取り込む。

使い方:
    python import_kippu_daily.py --queue <x-queue-extra-YYYYMMDD.json> [--queue ...] [--day YYYY-MM-DD] [--dry-run]

- 元は Mac の朝の収集（~/agent-tools/coupon-daily）が書く受け渡しファイル（X_QUEUE_EXTRA/1）。
  取り込むのは source が kippu-daily の行で、5項目（商品名・発売期間・利用期間・値段・対象）が
  そろい、置き場の公式ドメイン上の https URL がある物だけ。
- 置き場は provider_registry.json の coverage_status が external_daily の会社。kippu_group で振り分ける。
  kippu_exclude_source_ids の会社（一覧に専用の行がある ANA・スカイマーク）は取り込まない。
  kippu_skip_if_listed_by の会社の最新の行と詳細URLが同じ物は、重ねて載せない。
- 朝の収集は毎日一部ずつしか確かめない。前の日までの行は終わる日（valid_until）まで残し、
  過ぎた行は「配布終了」にして、KEEP_ENDED_DAYS 日たったら外す。
- 収集側のIDは日によって変わるので、行のIDは置き場・商品名（整えた形）・終わる日から作る。
- 会社ごとに、その日のファイル（coupons_YYYY-MM-DD.json）・変化の記録（change_log.json）・
  取得の記録（provider_check_data/<id>/latest.json）を書く。--queue を複数渡すと日付の順に重ね、
  最後の日のファイルだけを書く（変化の記録はそれぞれの日付で残す）。
- 受け渡しファイルが無い日も --day だけで動かせる。前の日の行を持ち越し、終わった行を配布終了にする。
- 標準出力に1行のJSON（会社ごとの件数と外した理由）を出す。終了コード 0=成功 / 1=失敗。

2026-12-05 本人決定（クーポン情報を一覧1か所へ。きっぷは4つのまとまりで載せる）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
JST = timezone(timedelta(hours=9))
SOURCE = "kippu-daily"
COVERAGE = "external_daily"
ROW_SOURCE_TYPE = "official_kippu_daily"
FETCH_METHOD = "coupon-daily-kippu"
KEEP_ENDED_DAYS = 7
ACTIVE = "配布中"
ENDED = "配布終了"
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
PRTIMES_HOST = "prtimes.jp"
PRTIMES_PATH_RE = re.compile(r"/main/html/rd/p/\d+\.\d+\.html")
DASHES = str.maketrans({ch: "-" for ch in "~〜～−‐‑‒–—―－"})
MIN_ALIAS_TITLE = 4  # 名前の包み合いで同じ行とみなす、短い方の最小の長さ
# 5項目（受け渡しファイルでの名前 → 表示名）
REQUIRED = (
    ("title", "商品名"),
    ("reservation_period", "発売期間"),
    ("usage_period", "利用期間"),
    ("discount", "値段"),
    ("conditions", "対象"),
)


def now_jst() -> datetime:
    return datetime.now(JST)


def parse_day(value: Any) -> date | None:
    if not isinstance(value, str) or not DATE_RE.fullmatch(value.strip()):
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def normalize_title(text: Any) -> str:
    """空白・全角半角・波線とダッシュの違いを無視した商品名。"""
    return "".join(unicodedata.normalize("NFKC", str(text or "")).translate(DASHES).split()).casefold()


def find_alias(rows: dict[str, dict[str, Any]], new: dict[str, Any]) -> str:
    """名前の書き方だけが違う同じきっぷの行を探す。

    朝の収集は同じきっぷを「冬の早得21」「冬の早得21【仙台－名古屋・2等】」のように書き分けることがある。
    終わる日が同じで、片方の名前がもう片方に丸ごと含まれる行が1つだけあれば、同じ行とみなす。
    """
    title = normalize_title(new.get("title"))
    matches = []
    for row_id_, row in rows.items():
        if row.get("valid_until") != new.get("valid_until"):
            continue
        other = normalize_title(row.get("title"))
        short, long_ = sorted((title, other), key=len)
        if len(short) >= MIN_ALIAS_TITLE and short in long_:
            matches.append(row_id_)
    return matches[0] if len(matches) == 1 else ""


def row_id(provider_id: str, title: str, valid_until: str) -> str:
    key = json.dumps([provider_id, normalize_title(title), valid_until], ensure_ascii=False)
    return f"{provider_id}-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:12]}"


def url_key(url: Any) -> str:
    """詳細URLの比べ方。末尾の / と index.html、問い合わせ部分の違いは同じとみなす。"""
    parts = urlsplit(str(url or "").strip())
    host = (parts.hostname or "").lower()
    if not host:
        return ""
    path = re.sub(r"/index\.html?$", "/", parts.path or "/").rstrip("/")
    return f"{host}{path}"


def host_ok(url: Any, domains: list[str]) -> bool:
    text = str(url or "").strip()
    if not text.startswith("https://"):
        return False
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    if not host:
        return False
    if host == PRTIMES_HOST:
        # 会社が自分で出したリリース本文だけ（会社番号の照合は朝の収集が済ませている）
        return not parts.query and not parts.fragment and bool(PRTIMES_PATH_RE.fullmatch(parts.path))
    return any(host == d or host.endswith("." + d) for d in domains)


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_registry(root: Path) -> list[dict[str, Any]]:
    return load_json(root / "config" / "provider_registry.json")["providers"]


def kippu_providers(registry: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [p for p in registry if p.get("coverage_status") == COVERAGE and p.get("kippu_group")]


def latest_snapshot(root: Path, data_dir: str | None, on_or_before: date | None = None) -> tuple[list[dict[str, Any]], str]:
    if not data_dir or not (root / data_dir).exists():
        return [], ""
    for path in sorted((root / data_dir).glob("coupons_*.json"), reverse=True):
        file_day = parse_day(path.stem.replace("coupons_", ""))
        if on_or_before and file_day and file_day > on_or_before:
            continue
        data = load_json(path)
        return (data if isinstance(data, list) else []), path.name
    return [], ""


def listed_url_keys(root: Path, registry: list[dict[str, Any]], provider_ids: list[str]) -> set[str]:
    """ほかの会社の最新の行にある詳細URL（パック旅行の重なりを外すため）。"""
    by_id = {p["id"]: p for p in registry}
    keys: set[str] = set()
    for provider_id in provider_ids:
        provider = by_id.get(provider_id) or {}
        rows, _ = latest_snapshot(root, provider.get("data_dir"))
        for row in rows:
            for field in ("detail_url", "source_url"):
                key = url_key(row.get(field))
                if key:
                    keys.add(key)
    return keys


def read_queue(path: Path) -> tuple[date, str, list[dict[str, Any]]]:
    doc = load_json(path)
    if not isinstance(doc, dict) or not isinstance(doc.get("coupons"), list):
        raise ValueError(f"受け渡しファイルの形が違う（coupons が無い）: {path}")
    day = parse_day(doc.get("day"))
    if day is None:
        match = re.search(r"(\d{4})(\d{2})(\d{2})", path.name)
        day = date(int(match.group(1)), int(match.group(2)), int(match.group(3))) if match else None
    if day is None:
        raise ValueError(f"日付が読めない: {path}")
    checked_at = str(doc.get("kippu_appended_at") or doc.get("generated_at") or "")
    return day, checked_at, [item for item in doc["coupons"] if isinstance(item, dict)]


def check_record(record: dict[str, Any], provider: dict[str, Any], day: date, listed: set[str]) -> str:
    """取り込めない理由を返す。取り込めるときは空。"""
    if str(record.get("source_id") or "") in set(provider.get("kippu_exclude_source_ids") or []):
        return f"一覧に専用の行がある会社（{record.get('source_id')}）"
    missing = [label for key, label in REQUIRED if not str(record.get(key) or "").strip()]
    if missing:
        return "5項目が足りない: " + "・".join(missing)
    url = str(record.get("official_url") or record.get("link") or "").strip()
    if not host_ok(url, list(provider.get("official_domains") or [])):
        return f"置き場の公式ドメイン上の https URL でない: {url or '(空)'}"
    end = parse_day(record.get("valid_until"))
    if end is None:
        return "終わる日が YYYY-MM-DD で入っていない"
    if end < day:
        return f"終わる日が過ぎている: {end.isoformat()}"
    if listed and url_key(url) in listed:
        return "ほかの会社の行と詳細URLが同じ（重ねない）"
    return ""


def to_row(record: dict[str, Any], provider: dict[str, Any], day: date, checked_at: str) -> dict[str, Any]:
    title = str(record.get("title") or "").strip()
    valid_until = str(record.get("valid_until") or "").strip()
    url = str(record.get("official_url") or record.get("link") or "").strip()
    return {
        "id": row_id(provider["id"], title, valid_until),
        "title": title,
        "category": str(record.get("company") or "").strip(),
        "type": provider.get("kippu_row_type") or "kippu",
        "display_type": "campaign",
        "discount": str(record.get("discount") or "").strip(),
        "stock_status": ACTIVE,
        "booking_period": str(record.get("reservation_period") or "").strip(),
        "travel_period": str(record.get("usage_period") or "").strip(),
        "conditions": str(record.get("conditions") or "").strip(),
        "coupon_codes": [],
        "detail_url": url,
        "source_url": str(record.get("found_url") or "").strip() or url,
        "source_type": ROW_SOURCE_TYPE,
        "fetch_method": FETCH_METHOD,
        "confidence": "high",
        "classification": "publishable",
        "evidence_quote": str(record.get("note") or "").strip(),
        "official_checked_at": checked_at or day.isoformat(),
        "valid_until": valid_until,
        "valid_until_basis": str(record.get("valid_until_basis") or "").strip(),
        "kippu_group": provider.get("kippu_group", ""),
        "source_id": str(record.get("source_id") or "").strip(),
        "first_seen": day.isoformat(),
        "last_verified": day.isoformat(),
    }


def event(day: date, kind: str, row: dict[str, Any]) -> dict[str, str]:
    return {
        "date": day.isoformat(),
        "type": kind,
        "category": row.get("category", ""),
        "id": row["id"],
        "title": row.get("title", ""),
        "discount": row.get("discount", ""),
    }


def merge_day(
    previous: list[dict[str, Any]], fresh: list[dict[str, Any]], day: date
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """前の日までの行に、その日に確かめた行を重ね、終わった行を配布終了にする。"""
    rows = {row["id"]: dict(row) for row in previous if isinstance(row, dict) and row.get("id")}
    events: list[dict[str, str]] = []
    for new in fresh:
        key = new["id"] if new["id"] in rows else find_alias(rows, new)
        if not key:
            rows[new["id"]] = dict(new)
            events.append(event(day, "新規", new))
            continue
        old = rows[key]
        # IDは最初の行のまま。名前・URLなどは新しく確かめた方に替える
        merged = {**old, **new, "id": key, "first_seen": old.get("first_seen") or new["first_seen"]}
        if old.get("stock_status") == ENDED:
            events.append(event(day, "配布再開", merged))
        rows[key] = merged
    kept = []
    for row in rows.values():
        end = parse_day(row.get("valid_until"))
        if end is not None and end < day:
            if row.get("stock_status") != ENDED:
                row["stock_status"] = ENDED
                events.append(event(day, "配布終了", row))
            if end < day - timedelta(days=KEEP_ENDED_DAYS):
                continue
        else:
            row["stock_status"] = ACTIVE
        kept.append(row)
    kept.sort(key=lambda r: (r.get("stock_status") != ACTIVE, r.get("valid_until", ""), r.get("title", "")))
    return kept, events


def append_change_log(path: Path, events: list[dict[str, str]]) -> list[dict[str, str]]:
    log = load_json(path) if path.exists() else []
    if not isinstance(log, list):
        raise ValueError(f"変化の記録の形が違う: {path}")
    have = {(item.get("date"), item.get("type"), item.get("id")) for item in log if isinstance(item, dict)}
    for item in events:
        key = (item["date"], item["type"], item["id"])
        if key not in have:
            log.append(item)
            have.add(key)
    return log


def run(
    root: Path,
    queue_paths: list[Path],
    day: date | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    registry = load_registry(root)
    providers = kippu_providers(registry)
    by_group = {p["kippu_group"]: p for p in providers}
    queues = sorted((read_queue(path) for path in queue_paths), key=lambda item: item[0])
    final_day = day or (queues[-1][0] if queues else now_jst().date())
    if queues and queues[-1][0] > final_day:
        raise ValueError(f"受け渡しファイルの日付（{queues[-1][0]}）が --day より後")
    if not queues or queues[-1][0] < final_day:
        queues.append((final_day, "", []))

    state: dict[str, list[dict[str, Any]]] = {}
    for provider in providers:
        rows, _ = latest_snapshot(root, provider["data_dir"], on_or_before=final_day)
        state[provider["id"]] = rows
    listed = {
        provider["id"]: listed_url_keys(root, registry, list(provider.get("kippu_skip_if_listed_by") or []))
        for provider in providers
    }
    events: dict[str, list[dict[str, str]]] = {p["id"]: [] for p in providers}
    verified: dict[str, int] = {p["id"]: 0 for p in providers}
    checked: dict[str, str] = {p["id"]: "" for p in providers}
    dropped: list[dict[str, str]] = []
    other_source = 0

    for queue_day, checked_at, records in queues:
        fresh: dict[str, dict[str, dict[str, Any]]] = {p["id"]: {} for p in providers}
        for record in records:
            if record.get("source") != SOURCE:
                other_source += 1
                continue
            title = str(record.get("title") or "").strip() or "(商品名なし)"
            provider = by_group.get(str(record.get("kippu_group") or ""))
            if provider is None:
                dropped.append({"day": queue_day.isoformat(), "title": title,
                                "reason": f"置き場の無い kippu_group: {record.get('kippu_group') or '(空)'}"})
                continue
            reason = check_record(record, provider, queue_day, listed[provider["id"]])
            if reason:
                dropped.append({"day": queue_day.isoformat(), "title": title, "reason": reason})
                continue
            row = to_row(record, provider, queue_day, checked_at)
            fresh[provider["id"]][row["id"]] = row
        for provider in providers:
            rows, day_events = merge_day(state[provider["id"]], list(fresh[provider["id"]].values()), queue_day)
            state[provider["id"]] = rows
            events[provider["id"]].extend(day_events)
            if fresh[provider["id"]]:
                verified[provider["id"]] += len(fresh[provider["id"]])
                checked[provider["id"]] = checked_at or queue_day.isoformat()

    stamp = now_jst().isoformat()
    summary: dict[str, Any] = {}
    for provider in providers:
        pid = provider["id"]
        rows = state[pid]
        active = sum(1 for row in rows if row.get("stock_status") == ACTIVE)
        file_name = f"coupons_{final_day.isoformat()}.json"
        summary[pid] = {
            "active": active,
            "ended": len(rows) - active,
            "verified": verified[pid],
            "new": sum(1 for item in events[pid] if item["type"] == "新規"),
            "ended_now": sum(1 for item in events[pid] if item["type"] == "配布終了"),
            "file": f"{provider['data_dir']}/{file_name}",
        }
        if dry_run:
            continue
        data_dir = root / provider["data_dir"]
        write_json(data_dir / file_name, rows)
        write_json(data_dir / "change_log.json", append_change_log(data_dir / "change_log.json", events[pid]))
        write_json(root / "provider_check_data" / pid / "latest.json", {
            "provider_id": pid,
            "provider_label": provider.get("label", pid),
            "check_type": "official_page_candidate",
            "started_at": stamp,
            "completed_at": stamp,
            "official_fetched_at": checked[pid],
            "fetch_location": provider.get("fetch_location", ""),
            "source_note": "Macの朝の収集が公式で5項目を確かめたきっぷを import_kippu_daily.py で取り込んだ",
            "ai_used": False,
            "codex_audit_required": False,
            "status": "success" if verified[pid] else "unchanged",
            "change_kind": "changed" if events[pid] else "unchanged",
            "data_date": final_day.isoformat(),
            "latest_file": file_name,
            "coupon_count": active,
            "verified_count": verified[pid],
            "error": "",
            "freshness_status": "fresh",
        })
    return {
        "ok": True,
        "day": final_day.isoformat(),
        "dry_run": dry_run,
        "queues": [str(path) for path in queue_paths],
        "providers": summary,
        "dropped": dropped,
        "other_source": other_source,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--queue", action="append", default=[], help="受け渡しファイル（複数可）")
    parser.add_argument("--day", help="書く日（YYYY-MM-DD）。省くと受け渡しファイルの最後の日")
    parser.add_argument("--root", default=str(ROOT), help="監視リポジトリの場所")
    parser.add_argument("--dry-run", action="store_true", help="書かずに件数だけ出す")
    args = parser.parse_args(argv)
    day = None
    if args.day:
        day = parse_day(args.day)
        if day is None:
            print(json.dumps({"ok": False, "error": f"--day が YYYY-MM-DD でない: {args.day}"}, ensure_ascii=False))
            return 1
    try:
        result = run(Path(args.root), [Path(p) for p in args.queue], day=day, dry_run=args.dry_run)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": f"{exc.__class__.__name__}: {exc}"}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
