#!/usr/bin/env python3
"""取得候補・Codex監査・WP日次上限・下書き保護の回帰テスト。"""

from __future__ import annotations

import json
import tempfile
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlparse

import codex_audit_runner as audit_runner
import official_deal_monitor as monitor
import provider_check_runner as runner
import wp_coupon_updater as updater
import wp_review_orchestrator as wp_orchestrator
from deal_audit_schema import validate_audit_result

SOURCE_URL = "https://example.com/deals"
SOURCE_TEXT = (
    "夏セール 2026年7月10日から2026年7月31日まで 最大3,000円OFF "
    "クーポンコード SUMMER3000 対象商品限定"
)


def valid_result(candidate_id: str, discount: str = "最大3,000円OFF") -> dict:
    evidence = SOURCE_TEXT.replace("3,000", "4,000") if "4,000" in discount else SOURCE_TEXT
    return {
        "schema_version": 1,
        "candidate_id": candidate_id,
        "provider_id": "sample",
        "page_summary": "夏セール",
        "change_summary": "割引内容を確認",
        "recommendation": "draft",
        "priority": 70,
        "uncertainty_reasons": [],
        "audit_notes": "公式ページ本文だけで確認",
        "deals": [
            {
                "title": "夏セール",
                "campaign_type": "coupon",
                "status": "active",
                "classification": "publishable",
                "discount": discount,
                "coupon_code": "SUMMER3000",
                "booking_start": "2026-07-10",
                "booking_end": "2026-07-31",
                "travel_start": None,
                "travel_end": None,
                "eligibility": "対象商品限定",
                "official_url": SOURCE_URL,
                "evidence_quote": evidence,
                "confidence": "high",
            }
        ],
    }


# GitHub Actions（海外IP）から定期取得する会社
CLOUD_DAILY_IDS = {
    "his",
    "jtb",
    "knt",
    "jalpack",
    "jalan",
    "rakuten_travel",
    "rurubu_travel",
    "tobu_top_tours",
    "asoview",
}
# 海外IPでは拒否されるため、日本のMacから定期取得する会社
JP_DAILY_IDS = {"booking", "ikkyu", "yahoo_travel"}
ALWAYS_ON_IDS = CLOUD_DAILY_IDS | JP_DAILY_IDS
ON_DEMAND_DEEP_IDS = {
    "relux",
    "activityjapan",
    "club_tourism",
    "jr_tokai_tours",
    "skypack_tours",
    "yomiuri_travel",
    "toku",
}


def test_registry_frequency_counts() -> None:
    registry = runner.load_registry()
    # 割引きっぷの4つは朝の収集が書く置き場で、取得の実行には入らない（2026-12-05）
    external = {provider["id"] for provider in registry if runner.is_external_collected(provider)}
    assert external == {"kippu_jr", "kippu_ferry", "kippu_air", "kippu_package"}
    providers = [provider for provider in registry if not runner.is_external_collected(provider)]
    assert len(providers) == 46
    daily = {provider["id"] for provider in providers if provider["cadence_days"] == 1}
    assert daily == ALWAYS_ON_IDS
    assert sum(provider["cadence_days"] == 5 for provider in providers) == 0
    on_demand = [provider for provider in providers if runner.is_on_demand(provider)]
    assert len(on_demand) == 46 - len(ALWAYS_ON_IDS)
    for provider in on_demand:
        for offset in range(7):
            assert not runner.provider_due(provider, date(2026, 9, 18 + offset)), provider["id"]


def test_scope_due_selects_only_always_on_providers() -> None:
    providers = runner.load_registry()
    due = runner.select_providers(providers, "due", "", date(2026, 9, 18))
    assert {provider["id"] for provider in due} == CLOUD_DAILY_IDS
    on_demand = runner.select_providers(providers, "on_demand", "", date(2026, 9, 18))
    assert ON_DEMAND_DEEP_IDS <= {provider["id"] for provider in on_demand}


def test_excluded_providers_are_dropped_from_every_selection() -> None:
    """HISはself-hostedランナー（日本のMac）が取るため、本線の実行から外せる。"""
    providers = runner.load_registry()
    for scope in ("due", "daily", "all", "on_demand"):
        selected = {
            provider["id"]
            for provider in runner.select_providers(
                providers, scope, "", date(2026, 9, 18), exclude_provider_ids={"his"}
            )
        }
        assert "his" not in selected, scope
    assert {provider["id"] for provider in runner.select_providers(providers, "due", "", date(2026, 9, 18))} == CLOUD_DAILY_IDS
    # 会社ID直指定でも、外した会社は実行しない
    assert (
        runner.select_providers(providers, "all", "his", exclude_provider_ids={"his"}) == []
    )
    # 外していない会社の直指定はそのまま通る
    assert [
        provider["id"]
        for provider in runner.select_providers(
            providers, "all", "jtb", exclude_provider_ids={"his"}
        )
    ] == ["jtb"]


def test_jp_only_providers_are_kept_out_of_cloud_runs() -> None:
    providers = runner.load_registry()
    jp_only = {provider["id"] for provider in providers if runner.is_jp_only(provider)}
    assert jp_only == JP_DAILY_IDS
    # まとめ実行では必ず外れる（海外IPのGitHub Actionsでは拒否される）
    for scope in ("due", "daily", "all", "on_demand"):
        selected = {provider["id"] for provider in runner.select_providers(providers, scope, "")}
        assert not (selected & JP_DAILY_IDS), scope
    # 日本のMacからは --scope jp_mac でまとめて、または会社ID直指定で取得する
    assert {
        provider["id"] for provider in runner.select_providers(providers, "jp_mac", "")
    } == JP_DAILY_IDS
    for provider_id in sorted(JP_DAILY_IDS):
        selected = runner.select_providers(providers, "due", provider_id)
        assert [provider["id"] for provider in selected] == [provider_id]


def test_five_restored_providers_are_fetched_without_deep_flag() -> None:
    """るるぶ・東武・アソビュー・Booking・一休は定期取得の対象（2026-10-20 復活）。"""
    providers = {provider["id"]: provider for provider in runner.load_registry()}
    for provider_id in ("rurubu_travel", "tobu_top_tours", "asoview", "booking", "ikkyu"):
        provider = providers[provider_id]
        assert not runner.is_on_demand(provider), provider_id
        assert provider["cadence_days"] == 1
        assert provider["freshness_sla_hours"] == 30
    # るるぶは専用スクレイパー
    assert "rurubu_travel" in runner.REAL_MONITOR_COMMANDS
    # 一休は公式ページの登録待ち（PR #24）。登録後は --deep なしで深掘りできること
    if providers["ikkyu"].get("official_sources"):
        assert runner.deep_dive_allowed(providers["ikkyu"], deep=False, explicit=False)
    # 公式ページを登録済みの3社は --deep なしでも深掘りする
    for provider_id in ("tobu_top_tours", "asoview", "booking"):
        assert runner.deep_dive_allowed(providers[provider_id], deep=False, explicit=False)


def test_on_demand_providers_have_official_sources_and_deep_flag_gate() -> None:
    providers = {provider["id"]: provider for provider in runner.load_registry()}
    for provider_id in ON_DEMAND_DEEP_IDS:
        provider = providers[provider_id]
        assert provider["coverage_status"] == "official_on_demand"
        assert provider["official_sources"], provider_id
        # 公式ドメインが無いとCodex監査の結果が全件はじかれる
        assert provider.get("official_domains"), provider_id
        assert provider["data_dir"] == f"official_coupon_data/{provider_id}"
        assert provider["legacy_data_dir"] == f"manual_coupon_data/{provider_id}"
        # --scope all だけでは深掘りしない。--deep か --provider-id 直指定が必要
        assert not runner.deep_dive_allowed(provider, deep=False, explicit=False)
        assert runner.deep_dive_allowed(provider, deep=True, explicit=False)
        assert runner.deep_dive_allowed(provider, deep=False, explicit=True)
    # 常時監視で official_sources がある会社は従来どおり常に深掘り
    assert runner.deep_dive_allowed(providers["jalan"], deep=False, explicit=False)


def test_http_404_and_429_are_not_success() -> None:
    response_404 = Mock(status_code=404)
    response_429 = Mock(status_code=429)
    with patch.object(runner.requests, "head", side_effect=[response_404, response_429]):
        not_found = runner.check_url("https://example.com/missing", 1)
        rate_limited = runner.check_url("https://example.com/limited", 1)
    assert not not_found["ok"] and not_found["classification"] == "not_found"
    assert not rate_limited["ok"] and rate_limited["classification"] == "rate_limited"


def test_response_decoder_handles_shift_jis_and_utf8_despite_latin1_header() -> None:
    shift_jis_html = '<html><head><meta charset="Shift_JIS"></head><body>じゃらんクーポン</body></html>'
    shift_jis_response = Mock(
        content=shift_jis_html.encode("cp932"),
        encoding="ISO-8859-1",
        apparent_encoding="Windows-1252",
    )
    assert "じゃらんクーポン" in monitor._decode_response_html(shift_jis_response)

    utf8_html = '<html><head><meta charset="UTF-8"></head><body>楽天トラベルクーポン</body></html>'
    utf8_response = Mock(
        content=utf8_html.encode("utf-8"),
        encoding="ISO-8859-1",
        apparent_encoding="Windows-1252",
    )
    assert "楽天トラベルクーポン" in monitor._decode_response_html(utf8_response)


def test_jalan_discovery_keeps_only_allowlisted_representative_pages() -> None:
    source = {
        "url": "https://www.jalan.net/jalancponsum/",
        "discover_links": True,
        "discovery_path_patterns": [
            r"^/theme/jalancouponfes/?$",
            r"^/discountCoupon/CAM[0-9]+/?$",
        ],
        "max_discovered_links": 8,
    }
    html = """
    <a href="/theme/jalancouponfes/?ccnt=tracking">クーポンフェス</a>
    <a href="https://www.jalan.net/discountCoupon/CAM1322324/#detail">直接クーポン</a>
    <a href="/discountCoupon/CAM1322324/?ccnt=duplicate">重複</a>
    <a href="/jalancponsum/zenkoku/">個別宿1,000件</a>
    <a href="https://example.com/discountCoupon/CAM999/">外部</a>
    """

    assert monitor._discover_official_urls(html, source) == [
        "https://www.jalan.net/theme/jalancouponfes/",
        "https://www.jalan.net/discountCoupon/CAM1322324/",
    ]


def test_discovery_allowed_hosts_allows_official_subdomain_only() -> None:
    source = {
        "url": "https://travel.rakuten.co.jp/",
        "discover_links": True,
        "discovery_allowed_hosts": [
            "travel.rakuten.co.jp",
            "event.travel.rakuten.co.jp",
        ],
        "discovery_path_patterns": [
            r"^/special/(supersale|blackfriday)[A-Za-z0-9_-]*/?$",
            r"^/camp/[A-Za-z0-9_-]+/?$",
        ],
        "max_discovered_links": 6,
    }
    html = """
    <a href="https://event.travel.rakuten.co.jp/special/supersale/?l-id=top">スーパーSALE</a>
    <a href="/camp/50luxday/?utm_source=top">5と0のつく日</a>
    <a href="https://travel.rakuten.co.jp/special/sustainability/">サステナビリティ</a>
    <a href="https://example.com/special/supersale/">外部サイト</a>
    """

    assert monitor._discover_official_urls(html, source) == [
        "https://event.travel.rakuten.co.jp/special/supersale/",
        "https://travel.rakuten.co.jp/camp/50luxday/",
    ]


def test_expanded_discovery_hubs_in_registry() -> None:
    providers = {provider["id"]: provider for provider in runner.load_registry()}

    jalan_sources = {s["url"]: s for s in providers["jalan"]["official_sources"]}
    assert jalan_sources["https://www.jalan.net/theme/specialweek/"]["discover_links"] is True
    assert jalan_sources["https://www.jalan.net/theme/otoku_10days/"]["discover_links"] is True

    rakuten_sources = {s["url"]: s for s in providers["rakuten_travel"]["official_sources"]}
    top_hub = rakuten_sources["https://travel.rakuten.co.jp/"]
    assert top_hub["source_role"] == "discovery_hub"
    assert top_hub["include_in_audit"] is False
    assert "event.travel.rakuten.co.jp" in top_hub["discovery_allowed_hosts"]
    assert rakuten_sources["https://travel.rakuten.co.jp/coupon/"]["discover_links"] is True

    asoview_sources = {s["url"]: s for s in providers["asoview"]["official_sources"]}
    assert asoview_sources["https://www.asoview.com/coupon/"]["discover_links"] is True
    assert asoview_sources["https://www.asoview.com/coupon/"]["discovered_fetch_method"] == "playwright"


def test_jalan_registry_uses_representative_scope_and_manual_queue() -> None:
    jalan = next(provider for provider in runner.load_registry() if provider["id"] == "jalan")
    official_urls = {source["url"] for source in jalan["official_sources"]}

    assert jalan["coverage_scope"] == "curated_representative"
    assert jalan["count_scope_label"] == "代表クーポン"
    assert "https://www.jalan.net/jalancponsum/zenkoku/" not in official_urls
    assert "https://www.jalan.net/jalancponsum/" in official_urls
    assert len(jalan["manual_sources"]) == 7
    assert any(
        source["access_mode"] == "login_required"
        for source in jalan["manual_sources"]
    )


# じゃらん遊び体験のスペシャルウィークは、開催中でも本文に終了文が常設で載る。
# 監査がこの文だけを見て ended にしないよう、掲載期間を根拠にする注意書きを
# 取得元の purpose に持たせ、それが監査候補まで届くことを確認する。
SPECIALWEEK_PAGE_TEXT = (
    "じゃらん遊び・体験予約 スペシャルウィーク "
    "掲載期間：2026年10月30日〜2026年11月19日 "
    "エリアで探す おすすめのジャンル 注目の体験スポット "
    "『じゃらん 遊び・体験スペシャルウィーク』は11/19（木）をもちまして終了いたしました。 "
    "ご利用ありがとうございました。"
)


def test_jalan_activity_specialweek_end_check_uses_posting_period_not_end_sentence() -> None:
    provider = next(
        item for item in runner.load_registry() if item["id"] == "jalan_activity"
    )
    specialweek = next(
        source
        for source in provider["official_sources"]
        if source["url"] == "https://www.jalan.net/activity/theme/specialweek/"
    )

    # 掲載期間を根拠にすること、終了文で判定しないことが purpose に書かれている
    assert "掲載期間" in specialweek["purpose"]
    assert "終了いたしました" in specialweek["purpose"]
    assert "ended にしない" in specialweek["purpose"]
    assert "スペシャルウィーク" in provider["note"]

    # 監査候補には、終了文・掲載期間の両方と注意書きが一緒に渡る
    source_result = monitor._source_result(
        specialweek,
        ok=True,
        status_code=200,
        fetch_method="html",
        text=SPECIALWEEK_PAGE_TEXT,
        error="",
    )
    candidate = monitor._candidate_sources([source_result])[0]
    assert "掲載期間：2026年10月30日〜2026年11月19日" in candidate["text"]
    assert "終了いたしました" in candidate["text"]
    assert "掲載期間" in candidate["purpose"]


def test_stage2_official_sources_are_registered_and_domains_cover_them() -> None:
    providers = {item["id"]: item for item in runner.load_registry()}

    yumeyado_urls = {source["url"] for source in providers["yumeyado"]["official_sources"]}
    assert "https://itunes.apple.com/lookup?id=6450523196&country=jp" in yumeyado_urls
    assert "https://prtimes.jp/companyrdf.php?company_id=16236" in yumeyado_urls
    # yumeyado.jp 配下は匿名HTTPもPlaywrightも403のため自動取得に入れない
    assert not any(url.startswith("https://yumeyado.jp/") for url in yumeyado_urls)
    assert {source["url"] for source in providers["yumeyado"]["manual_sources"]} == {
        "https://yumeyado.jp/lp/cpn",
        "https://yumeyado.jp/lp",
    }

    expedia_urls = {source["url"] for source in providers["expedia"]["official_sources"]}
    assert (
        "https://epotoku.eposcard.co.jp/detail/index.html?ssfid=24784" in expedia_urls
    )
    # 404になったJCBの旧キャンペーンページは持たない
    assert not any("c23_012hotelscom" in url for url in expedia_urls)
    hotels_urls = {source["url"] for source in providers["hotels"]["official_sources"]}
    assert not any("c23_012hotelscom" in url for url in hotels_urls)

    # official_domains が欠けるとCodex監査の結果が全件はじかれる
    for provider_id in ("jalan_activity", "yumeyado", "skyscanner", "expedia", "hotels"):
        provider = providers[provider_id]
        domains = provider["official_domains"]
        for source in provider["official_sources"]:
            host = urlparse(source["url"]).hostname or ""
            assert any(
                host == domain or host.endswith(f".{domain}") for domain in domains
            ), f"{provider_id}: {host}"


def test_latest_per_provider_applies_only_newest_and_never_backfills_old() -> None:
    old_root = audit_runner.ROOT
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        audit_runner.configure_root(root)
        try:
            for suffix, fetched_at, content_hash in [
                ("old", "2026-08-10T08:00:00+09:00", "old-hash"),
                ("new", "2026-08-11T08:00:00+09:00", "new-hash"),
            ]:
                candidate = {
                    "schema_version": 1,
                    "candidate_id": f"sample-{suffix}",
                    "provider_id": "sample",
                    "provider_label": "Sample",
                    "change_kind": "baseline",
                    "content_hash": content_hash,
                    "fetched_at": fetched_at,
                    "data_dir": "official_coupon_data/sample",
                    "official_domains": ["example.com"],
                    "sources": [
                        {
                            "url": SOURCE_URL,
                            "verification_result": "confirmed",
                            "text": SOURCE_TEXT,
                        }
                    ],
                    "previous_coupons": [],
                }
                audit_runner.write_json(
                    root / "codex_audit_queue" / "sample" / f"{candidate['candidate_id']}.json",
                    candidate,
                )
                audit_runner.write_json(
                    audit_runner.result_path_for(candidate),
                    valid_result(candidate["candidate_id"]),
                )

            pending = audit_runner.pending_candidates(latest_per_provider=True)
            assert [item["candidate_id"] for item in pending] == ["sample-new"]

            summary = audit_runner.apply_all(latest_per_provider=True)
            assert summary["selection_mode"] == "latest_per_provider"
            assert [audit["candidate_id"] for audit in summary["audits"]] == ["sample-new"]
            assert audit_runner.pending_candidates(latest_per_provider=True) == []
            assert [
                item["candidate_id"] for item in audit_runner.pending_candidates()
            ] == ["sample-old"]
        finally:
            audit_runner.configure_root(old_root)


def test_official_fetch_queues_candidate_then_codex_applies_update() -> None:
    provider = {
        "id": "sample",
        "label": "Sample",
        "data_dir": "official_coupon_data/sample",
        "official_domains": ["example.com"],
        "official_sources": [{"url": SOURCE_URL, "fetch_method": "auto"}],
    }
    page_text = {"value": SOURCE_TEXT}

    def fake_fetch(_source, timeout=30):
        return {
            "url": SOURCE_URL,
            "ok": True,
            "status_code": 200,
            "fetch_method": "html",
            "text": page_text["value"],
            "error": "",
        }

    old_monitor_root = monitor.ROOT
    old_audit_root = audit_runner.ROOT
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        monitor.configure_root(root)
        audit_runner.configure_root(root)
        try:
            with patch.object(monitor, "fetch_official_source", side_effect=fake_fetch):
                baseline = monitor.run_official_deal_monitor(provider)
                assert baseline["status"] == "baseline_pending"
                assert baseline["codex_audit_required"]
                assert not list((root / provider["data_dir"]).glob("coupons_*.json"))

                candidate_path = root / baseline["audit_candidate_path"]
                candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
                result_path = audit_runner.result_path_for(candidate)
                audit_runner.write_json(result_path, valid_result(candidate["candidate_id"]))
                baseline_summary = audit_runner.apply_all()
                assert not baseline_summary["eligible_candidates"]
                assert list((root / provider["data_dir"]).glob("coupons_*.json"))

                page_text["value"] = SOURCE_TEXT.replace("3,000", "4,000")
                changed = monitor.run_official_deal_monitor(provider)
                assert changed["status"] == "audit_pending"
                changed_candidate_path = root / changed["audit_candidate_path"]
                changed_candidate = json.loads(changed_candidate_path.read_text(encoding="utf-8"))
                changed_result_path = audit_runner.result_path_for(changed_candidate)
                audit_runner.write_json(
                    changed_result_path,
                    valid_result(changed_candidate["candidate_id"], "最大4,000円OFF"),
                )
                changed_summary = audit_runner.apply_all()
                assert len(changed_summary["eligible_candidates"]) == 1
                assert changed_summary["eligible_candidates"][0]["semantic_changed"]
        finally:
            monitor.configure_root(old_monitor_root)
            audit_runner.configure_root(old_audit_root)


def test_discovery_hub_is_not_audited_but_its_representative_page_is() -> None:
    hub_url = "https://www.jalan.net/jalancponsum/"
    campaign_url = "https://www.jalan.net/theme/jalancouponfes/"
    provider = {
        "id": "jalan",
        "label": "じゃらん",
        "data_dir": "official_coupon_data/jalan",
        "official_domains": ["jalan.net"],
        "coverage_scope": "curated_representative",
        "count_scope_label": "代表クーポン",
        "official_sources": [
            {
                "url": hub_url,
                "fetch_method": "auto",
                "include_in_audit": False,
                "discover_links": True,
            }
        ],
    }

    def fake_fetch(source, timeout=30):
        is_hub = source["url"] == hub_url
        return {
            "url": source["url"],
            "ok": True,
            "status_code": 200,
            "fetch_method": "html",
            "text": "入口ページ" if is_hub else SOURCE_TEXT,
            "error": "",
            "purpose": source.get("purpose", ""),
            "source_role": source.get("source_role", "official_source"),
            "include_in_audit": source.get("include_in_audit", True),
            "discovered_from": source.get("discovered_from", ""),
            "discovered_urls": [campaign_url] if is_hub else [],
        }

    old_root = monitor.ROOT
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        monitor.configure_root(root)
        try:
            with patch.object(monitor, "fetch_official_source", side_effect=fake_fetch):
                check = monitor.run_official_deal_monitor(provider)
            candidate = json.loads(
                (root / check["audit_candidate_path"]).read_text(encoding="utf-8")
            )

            assert check["discovered_source_count"] == 1
            assert check["audit_source_count"] == 1
            assert [source["url"] for source in candidate["sources"]] == [campaign_url]
            assert candidate["coverage_scope"] == "curated_representative"
        finally:
            monitor.configure_root(old_root)


def test_audit_validation_rejects_unquoted_evidence() -> None:
    candidate = {
        "schema_version": 1,
        "candidate_id": "sample-123",
        "provider_id": "sample",
        "official_domains": ["example.com"],
        "sources": [
            {
                "url": SOURCE_URL,
                "verification_result": "confirmed",
                "text": SOURCE_TEXT,
            }
        ],
    }
    result = valid_result(candidate["candidate_id"])
    result["deals"][0]["evidence_quote"] = "候補ファイルに存在しない文章"
    errors = validate_audit_result(candidate, result)
    assert any("evidence_quote" in error for error in errors)


def test_ignore_non_deal_change_marks_update_processed() -> None:
    candidate = {
        "schema_version": 1,
        "candidate_id": "sample-ignore-1",
        "provider_id": "sample",
        "provider_label": "Sample",
        "change_kind": "update",
        "content_hash": "ignored-hash",
        "data_dir": "official_coupon_data/sample",
        "official_domains": ["example.com"],
        "sources": [
            {
                "url": SOURCE_URL,
                "verification_result": "confirmed",
                "text": SOURCE_TEXT,
            }
        ],
        "previous_coupons": [{"id": "existing", "title": "既存クーポン"}],
    }
    result = {
        "schema_version": 1,
        "candidate_id": candidate["candidate_id"],
        "provider_id": "sample",
        "page_summary": "ナビゲーション変更のみ",
        "change_summary": "クーポン情報の変更なし",
        "recommendation": "ignore",
        "priority": 0,
        "uncertainty_reasons": [],
        "audit_notes": "",
        "deals": [],
    }
    old_root = audit_runner.ROOT
    with tempfile.TemporaryDirectory() as tmp:
        audit_runner.configure_root(Path(tmp))
        try:
            applied = audit_runner.apply_candidate(candidate, result)
            assert applied["status"] == "processed"
            assert applied["ignored_non_deal_change"]
            state = json.loads(
                (Path(tmp) / "official_source_data/sample/state.json").read_text(encoding="utf-8")
            )
            assert state["processed_hash"] == "ignored-hash"
        finally:
            audit_runner.configure_root(old_root)


def test_wp_daily_limit_queues_sixth_and_later_targets() -> None:
    pages = [
        {
            "ota": "sample",
            "slug": f"sample-{index}",
            "label": f"Sample {index}",
            "auto_review_enabled": True,
            "update_enabled": True,
        }
        for index in range(7)
    ]
    sites = {"sites": {"welltrip": {"pages": pages}}}
    run_summary = {
        "eligible_candidates": [
            {
                "candidate_id": "sample-update-1",
                "provider_id": "sample",
                "priority": 70,
                "change_summary": "新規クーポン",
            }
        ]
    }
    site_config = {
        "site_id": "welltrip",
        "wp_url": "https://example.com",
        "wp_user": "user",
        "wp_app_password": "password",
    }

    def fake_review(_site_config, page, dry_run=False):
        return {
            "site_id": "welltrip",
            "slug": page["slug"],
            "ota": page["ota"],
            "status": "dry_run" if dry_run else "review_ready",
        }

    old_root = wp_orchestrator.ROOT
    with tempfile.TemporaryDirectory() as tmp:
        wp_orchestrator.configure_root(Path(tmp))
        try:
            with patch.object(wp_orchestrator, "load_sites_config", return_value=sites), patch.object(
                wp_orchestrator, "load_site_config", return_value=site_config
            ), patch.object(wp_orchestrator, "review_page", side_effect=fake_review):
                current = datetime(2026, 7, 10, 9, 0, tzinfo=wp_orchestrator.JST)
                dry_run_summary = wp_orchestrator.run_reviews(
                    run_summary,
                    dry_run=True,
                    current=current,
                )
                assert dry_run_summary["overflow"]["pending_count"] == 2
                assert not wp_orchestrator.LEDGER_FILE.exists()

                summary = wp_orchestrator.run_reviews(run_summary, current=current)
                assert sum(result.get("status") == "review_ready" for result in summary["results"]) == 5
                assert summary["overflow"]["pending_count"] == 2
                assert summary["overflow"]["needs_user_input"]

                second = wp_orchestrator.run_reviews({}, current=current)
                assert not second["results"]
                assert second["overflow"]["pending_count"] == 2
                assert second["drafts_created_before_run"] == 5
        finally:
            wp_orchestrator.configure_root(old_root)


def test_human_edit_guard() -> None:
    site = {"site_id": "welltrip"}
    slug = "sample-coupon-update"
    content = "generated content"
    post = {"id": 10, "content": {"raw": content}}
    with tempfile.TemporaryDirectory() as tmp:
        old_state_file = updater.DRAFT_STATE_FILE
        updater.DRAFT_STATE_FILE = Path(tmp) / "wp_draft_state.json"
        try:
            updater.record_generated_draft(site, slug, 10, content)
            assert updater.human_edit_guard_reason(site, post, slug) == ""
            post["content"]["raw"] = "human edited content"
            assert "編集されています" in updater.human_edit_guard_reason(site, post, slug)
        finally:
            updater.DRAFT_STATE_FILE = old_state_file


def main() -> None:
    tests = [
        test_registry_frequency_counts,
        test_scope_due_selects_only_always_on_providers,
        test_jp_only_providers_are_kept_out_of_cloud_runs,
        test_five_restored_providers_are_fetched_without_deep_flag,
        test_on_demand_providers_have_official_sources_and_deep_flag_gate,
        test_http_404_and_429_are_not_success,
        test_response_decoder_handles_shift_jis_and_utf8_despite_latin1_header,
        test_latest_per_provider_applies_only_newest_and_never_backfills_old,
        test_official_fetch_queues_candidate_then_codex_applies_update,
        test_audit_validation_rejects_unquoted_evidence,
        test_ignore_non_deal_change_marks_update_processed,
        test_wp_daily_limit_queues_sixth_and_later_targets,
        test_human_edit_guard,
    ]
    for test in tests:
        test()
        print(f"  PASSED {test.__name__}")
    print("automation pipeline tests passed")


if __name__ == "__main__":
    main()


def test_one_provider_error_keeps_the_run_green() -> None:
    """1社の取得失敗では終了コード1にしない（他社の保存とダッシュボード更新を続ける）"""
    summaries = [
        {"provider_id": "his", "provider_label": "HIS", "status": "success"},
        {"provider_id": "kkday", "provider_label": "KKday", "status": "error", "error": "HTTP 403"},
        {"provider_id": "jtb", "provider_label": "JTB", "status": "success"},
    ]
    assert runner.report_run_outcome(summaries, fail_on_error=False) is False
    assert runner.report_run_outcome(summaries, fail_on_error=True) is True


def test_all_providers_error_still_fails_the_run() -> None:
    """全社失敗のときだけは、後続の生成に意味がないので失敗で止める"""
    summaries = [
        {"provider_id": "his", "provider_label": "HIS", "status": "error", "error": "timeout"},
        {"provider_id": "jtb", "provider_label": "JTB", "status": "error", "error": "timeout"},
    ]
    assert runner.report_run_outcome(summaries, fail_on_error=False) is True


def test_needs_review_is_not_counted_as_failure() -> None:
    """大量消失の要確認は失敗にしない"""
    summaries = [
        {"provider_id": "rurubu_travel", "provider_label": "るるぶトラベル", "status": "needs_review"},
        {"provider_id": "jtb", "provider_label": "JTB", "status": "success"},
    ]
    assert runner.report_run_outcome(summaries, fail_on_error=True) is False


def test_mass_disappearance_exit_code_becomes_needs_review() -> None:
    """スクレイパーが要確認コードで終わったら needs_review として記録する"""
    import subprocess

    provider = {
        "id": "rurubu_travel",
        "label": "るるぶトラベル",
        "data_dir": "rurubu_travel_coupon_data",
    }
    error = subprocess.CalledProcessError(runner.NEEDS_REVIEW_EXIT_CODE, ["python"])
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(runner, "STATUS_ROOT", Path(tmp)), patch.object(
            runner.subprocess, "run", side_effect=error
        ), patch.object(runner, "load_latest_coupons", return_value=([{"id": "A"}] * 60, "coupons_2026-10-19.json")):
            payload = runner.run_real_monitor(provider)

    assert payload["status"] == "needs_review"
    assert payload["needs_review"] is True
    assert payload["official_fetched_at"] == ""
    # 前回データの件数がそのまま残る
    assert payload["coupon_count"] == 60
    assert payload["data_date"] == "2026-10-19"


def test_real_monitor_failure_is_still_an_error() -> None:
    """要確認以外の異常終了は今までどおり失敗として記録する"""
    import subprocess

    provider = {"id": "jtb", "label": "JTB", "data_dir": "jtb_coupon_data"}
    error = subprocess.CalledProcessError(1, ["python"])
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(runner, "STATUS_ROOT", Path(tmp)), patch.object(
            runner.subprocess, "run", side_effect=error
        ), patch.object(runner, "load_latest_coupons", return_value=([], "")):
            payload = runner.run_real_monitor(provider)

    assert payload["status"] == "error"
    assert payload["error"] == "exit_code=1"


def test_unexpected_exception_is_recorded_per_provider() -> None:
    """1社で想定外の例外が出ても、その会社だけ失敗にして次の会社へ進む"""
    provider = {"id": "sample", "label": "Sample", "data_dir": "official_coupon_data/sample"}
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(runner, "STATUS_ROOT", Path(tmp)), patch.object(
            runner, "run_provider", side_effect=RuntimeError("boom")
        ):
            payload = runner.run_provider_safely(
                provider, timeout=1, max_urls=0, deep=False, explicit=False
            )
        saved = json.loads((Path(tmp) / "sample" / "latest.json").read_text(encoding="utf-8"))

    assert payload["status"] == "error"
    assert "RuntimeError: boom" in payload["error"]
    assert saved["status"] == "error"


def test_run_summary_lists_failed_and_needs_review_providers() -> None:
    """実行サマリーに失敗・要確認の会社IDを残す（ワークフローの表示に使う）"""
    summaries = [
        {"provider_id": "his", "status": "success"},
        {"provider_id": "kkday", "status": "error", "error": "HTTP 403"},
        {"provider_id": "rurubu_travel", "status": "needs_review"},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(runner, "STATUS_ROOT", Path(tmp)):
            latest = runner.write_run_summary("all", summaries)
        payload = json.loads(latest.read_text(encoding="utf-8"))

    assert payload["error_count"] == 1
    assert payload["error_provider_ids"] == ["kkday"]
    assert payload["needs_review_count"] == 1
    assert payload["needs_review_provider_ids"] == ["rurubu_travel"]


def _write_hint_sources(root: Path, rows: list[dict]) -> None:
    config = root / "config"
    config.mkdir(parents=True, exist_ok=True)
    (config / "hint_sources.json").write_text(
        json.dumps({"schema_version": 1, "sources": rows}, ensure_ascii=False),
        encoding="utf-8",
    )


def test_hint_sources_are_fetched_and_audited_only_when_active_and_official() -> None:
    """候補から足した公式ページ：有効・期限内・公式ドメインの行だけを監視先に加える"""
    registered_url = "https://travel.rakuten.co.jp/coupon/"
    hint_url = "https://travel.rakuten.co.jp/coupon/special/matsuri/"
    provider = {
        "id": "rakuten_travel",
        "label": "楽天トラベル",
        "data_dir": "official_coupon_data/rakuten_travel",
        "official_domains": ["travel.rakuten.co.jp"],
        "official_sources": [{"url": registered_url, "fetch_method": "auto"}],
    }
    rows = [
        {"provider_id": "rakuten_travel", "url": hint_url, "title": "お得なクーポン祭",
         "active": True, "expires_on": "2099-12-31"},
        # 台帳と同じURL（二重にしない）
        {"provider_id": "rakuten_travel", "url": registered_url + "?utm_source=x",
         "active": True, "expires_on": "2099-12-31"},
        # 無効・期限切れ・他社ドメイン・http・別会社は読まない
        {"provider_id": "rakuten_travel", "url": hint_url + "off/", "active": False,
         "expires_on": "2099-12-31"},
        {"provider_id": "rakuten_travel", "url": hint_url + "old/", "active": True,
         "expires_on": "2000-01-01"},
        {"provider_id": "rakuten_travel", "url": "https://example.com/coupon/",
         "active": True, "expires_on": "2099-12-31"},
        {"provider_id": "rakuten_travel", "url": "http://travel.rakuten.co.jp/camp/",
         "active": True, "expires_on": "2099-12-31"},
        {"provider_id": "jalan", "url": "https://www.jalan.net/theme/x/",
         "active": True, "expires_on": "2099-12-31"},
    ]
    fetched: list[str] = []

    def fake_fetch(source, timeout=30):
        fetched.append(source["url"])
        return {
            "url": source["url"], "ok": True, "status_code": 200, "fetch_method": "html",
            "text": SOURCE_TEXT, "error": "", "purpose": source.get("purpose", ""),
            "source_role": source.get("source_role", "official_source"),
            "include_in_audit": source.get("include_in_audit", True),
            "discovered_from": "", "discovered_urls": [],
        }

    old_root = monitor.ROOT
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _write_hint_sources(root, rows)
        monitor.configure_root(root)
        try:
            with patch.object(monitor, "fetch_official_source", side_effect=fake_fetch):
                check = monitor.run_official_deal_monitor(provider)
            candidate = json.loads(
                (root / check["audit_candidate_path"]).read_text(encoding="utf-8")
            )
        finally:
            monitor.configure_root(old_root)

    assert fetched == [registered_url, hint_url]
    assert check["hint_source_count"] == 1
    assert [source["url"] for source in candidate["sources"]] == [registered_url, hint_url]


def test_missing_or_broken_hint_sources_keep_registry_only() -> None:
    """登録ファイルが無い・壊れていても、台帳だけで今までどおり動く"""
    provider = {
        "id": "rakuten_travel",
        "official_domains": ["travel.rakuten.co.jp"],
        "official_sources": [{"url": "https://travel.rakuten.co.jp/coupon/"}],
    }
    old_root = monitor.ROOT
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        monitor.configure_root(root)
        try:
            assert monitor.load_hint_sources(provider) == []
            (root / "config").mkdir()
            (root / "config" / "hint_sources.json").write_text("{壊れた", encoding="utf-8")
            assert monitor.load_hint_sources(provider) == []
            (root / "config" / "hint_sources.json").write_text('{"sources": "x"}', encoding="utf-8")
            assert monitor.load_hint_sources(provider) == []
        finally:
            monitor.configure_root(old_root)
