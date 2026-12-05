"""じゃらん遊び体験は、特集2つの掲載期間だけを素のHTMLで読む（2026-12-05）。"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _provider() -> dict:
    registry = json.loads((ROOT / "config" / "provider_registry.json").read_text(encoding="utf-8"))
    providers = registry["providers"] if isinstance(registry, dict) else registry
    return next(p for p in providers if p["id"] == "jalan_activity")


def test_saves_to_official_data_dir_and_keeps_legacy() -> None:
    provider = _provider()
    assert provider["coverage_status"] == "official_on_demand"
    assert provider["data_dir"] == "official_coupon_data/jalan_activity"
    assert provider["legacy_data_dir"] == "manual_coupon_data/jalan_activity"


def test_reads_html_only_and_never_the_login_list() -> None:
    sources = _provider()["official_sources"]
    assert {s["fetch_method"] for s in sources} == {"html"}
    urls = [s["url"] for s in sources]
    assert "https://www.jalan.net/activity/theme/otoku_10days/" in urls
    assert "https://www.jalan.net/activity/theme/specialweek/" in urls
    assert not any("/activity/theme/coupon" in url for url in urls)


def test_audit_guide_has_jalan_activity_section() -> None:
    guide = (ROOT / "CLAUDE_COUPON_AUDIT.md").read_text(encoding="utf-8")
    assert "## じゃらん遊び体験の範囲" in guide
    assert "「掲載期間」は `booking_*` に入れる" in guide
