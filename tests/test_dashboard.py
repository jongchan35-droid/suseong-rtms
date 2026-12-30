from __future__ import annotations

import json
import struct
from datetime import date
from pathlib import Path

import pytest

from src.build_dashboard import build_dashboard, main as dashboard_main
from src.collectors import AptTradeCollector
from src.main import run_pipeline

FIXTURES_DIR = Path(__file__).parent / "fixtures"
PROJECT_ROOT = Path(__file__).resolve().parent.parent


class _FixedXmlCollector(AptTradeCollector):
    def __init__(self, xml_by_month: dict[str, str]) -> None:
        super().__init__(api_key="test_key")
        self._xml_by_month = xml_by_month

    def fetch_month(self, lawd_cd: str, deal_ymd: str):
        xml = self._xml_by_month.get(deal_ymd)
        if not xml:
            return []
        trades, _ = self.parse_response(xml, lawd_cd=lawd_cd, deal_ymd=deal_ymd)
        return trades


def _read_png_dimensions(png_path: Path) -> tuple[int, int]:
    raw = png_path.read_bytes()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", raw[16:24])
    return width, height


def test_build_dashboard_from_trades_json_and_pwa_assets(tmp_path: Path) -> None:
    trades_path = tmp_path / "data" / "trades.json"
    summary_path = tmp_path / "data" / "latest_summary.json"
    logs_dir = tmp_path / "logs"
    docs_dir = tmp_path / "docs"
    config_path = tmp_path / "filter_config.json"

    config_path.write_text(
        json.dumps(
            {
                "lawd_cd": "27260",
                "region_name": "대구광역시 수성구",
                "target_dongs": ["범어동", "수성동"],
                "apt_name_keywords": [],
                "area_m2": {"min": 59.0, "max": 135.0},
                "price_10k": {"min": 30000, "max": 200000},
                "exclude_direct_deal": False,
                "include_canceled": True,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    day1_xml = (FIXTURES_DIR / "apt_trade_day1.xml").read_text(encoding="utf-8")
    day2_xml = (FIXTURES_DIR / "apt_trade_day2.xml").read_text(encoding="utf-8")

    # 1일차 + 2일차 누적 스냅샷 생성
    assert (
        run_pipeline(
            base_date=date(2026, 12, 26),
            config_path=config_path,
            trades_path=trades_path,
            summary_path=summary_path,
            logs_dir=logs_dir,
            collector=_FixedXmlCollector({"202612": day1_xml}),
        )
        == 0
    )
    assert (
        run_pipeline(
            base_date=date(2026, 12, 27),
            config_path=config_path,
            trades_path=trades_path,
            summary_path=summary_path,
            logs_dir=logs_dir,
            collector=_FixedXmlCollector({"202612": day2_xml}),
        )
        == 0
    )

    html_path, data_path = build_dashboard(
        trades_path=trades_path,
        config_path=config_path,
        docs_dir=docs_dir,
    )

    assert html_path == docs_dir / "index.html"
    assert data_path == docs_dir / "data" / "dashboard_data.json"
    assert (docs_dir / "manifest.webmanifest").exists()
    assert (docs_dir / "sw.js").exists()

    # PNG 아이콘 3종(180/192/512) 크기 및 시그니처 검증
    for size in (180, 192, 512):
        icon_file = docs_dir / "icons" / f"icon-{size}.png"
        assert icon_file.exists()
        assert _read_png_dimensions(icon_file) == (size, size)

    # manifest.webmanifest 검증 (상대경로 및 메타)
    manifest = json.loads((docs_dir / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["name"] == "수성구 실거래"
    assert manifest["short_name"] == "수성실거래"
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "./index.html"
    assert manifest["scope"] == "./"
    assert all(icon["src"].startswith("./icons/") for icon in manifest["icons"])

    # dashboard_data.json 요약 및 최근 7일 변동 피드 검증
    payload = json.loads(data_path.read_text(encoding="utf-8"))
    summary = payload["summary"]
    assert summary["is_sample"] is False
    assert summary["last_run_date"] == "2026-12-27"
    assert summary["build_version"]
    assert summary["new_count"] == 3
    assert summary["new_clean_count"] == 3
    assert summary["canceled_count"] == 1
    assert summary["recent_30d_count"] == 8
    assert summary["recent_30d_clean_count"] == 5
    assert summary["recent_30d_top_trade"]["apt_nm"] == "범어센트럴푸르지오"
    assert summary["recent_30d_top_trade"]["deal_amount"] == 165000

    feed = payload["recent_7d_feed"]
    assert len(feed) == 2  # 2026-12-27, 2026-12-26
    assert feed[0]["date"] == "2026-12-27"
    assert feed[0]["is_today"] is True
    assert feed[0]["new_count"] == 3
    assert feed[0]["canceled_count"] == 1
    assert feed[1]["date"] == "2026-12-26"
    assert feed[1]["is_today"] is False
    assert feed[1]["new_count"] == 5

    # HTML PWA 메타·UX·캐시 우회·토글 검증
    html = html_path.read_text(encoding="utf-8")
    assert "__BUILD_VERSION__" not in html
    assert "viewport-fit=cover" in html
    assert 'name="theme-color"' in html
    assert 'name="apple-mobile-web-app-capable"' in html
    assert 'name="apple-mobile-web-app-status-bar-style"' in html
    assert 'href="./icons/icon-180.png"' in html
    assert 'href="./manifest.webmanifest"' in html
    assert "./data/dashboard_data.json" in html
    assert "?t=" in html
    assert "env(safe-area-inset-bottom)" in html
    assert 'id="refresh-btn"' in html
    assert "갱신 지연" in html
    assert 'id="changes-exclude-direct" checked' in html
    assert 'id="changes-exclude-canceled" checked' in html
    assert 'id="changes-favorites-only"' in html
    assert 'id="all-favorites-only"' in html
    assert 'id="trend-map-section"' in html
    assert 'id="trend-map-iframe"' in html
    assert 'id="map-link-naver"' in html
    assert 'id="map-link-kakao"' in html
    assert 'data-map-mode="jibun"' in html
    assert "maps.google.com/maps?q=" in html

    # sw.js Network-First 및 버전 치환 검증
    sw_text = (docs_dir / "sw.js").read_text(encoding="utf-8")
    assert "__BUILD_VERSION__" not in sw_text
    assert summary["build_version"] in sw_text
    assert "/data/dashboard_data.json" in sw_text
    assert "networkFirst" in sw_text


def test_build_dashboard_sample_mode_has_multiday_7d_feed(tmp_path: Path) -> None:
    trades_path = tmp_path / "data" / "trades.json"
    docs_dir = tmp_path / "docs"

    exit_code = dashboard_main(
        [
            "--sample",
            "--base-date",
            "2026-12-27",
            "--trades-path",
            str(trades_path),
            "--docs-dir",
            str(docs_dir),
        ]
    )

    assert exit_code == 0
    assert not trades_path.exists()

    payload = json.loads((docs_dir / "data" / "dashboard_data.json").read_text(encoding="utf-8"))
    assert payload["summary"]["is_sample"] is True
    assert len(payload["recent_7d_feed"]) >= 3
    assert payload["recent_7d_feed"][0]["is_today"] is True
    assert payload["recent_7d_feed"][0]["canceled_count"] >= 1


def test_build_dashboard_missing_trades_json_raises_and_exits_1(tmp_path: Path) -> None:
    missing_trades = tmp_path / "data" / "missing_trades.json"
    docs_dir = tmp_path / "docs"

    with pytest.raises(FileNotFoundError):
        build_dashboard(trades_path=missing_trades, docs_dir=docs_dir)

    exit_code = dashboard_main(
        [
            "--trades-path",
            str(missing_trades),
            "--docs-dir",
            str(docs_dir),
        ]
    )
    assert exit_code == 1


def test_github_actions_workflow_configuration() -> None:
    wf_path = PROJECT_ROOT / ".github" / "workflows" / "daily_trades.yml"
    assert wf_path.exists()
    content = wf_path.read_text(encoding="utf-8")

    assert 'cron: "17 23 * * *"' in content
    assert 'cron: "17 9 * * *"' in content
    assert "attempt-1:" in content
    assert "attempt-2:" in content
    assert "attempt-3:" in content
    assert "workflow_dispatch:" in content
    assert "contents: write" in content
    assert "secrets.DATA_GO_KR_API_KEY" in content
    assert "python -m src.main" in content
    assert "python -m src.build_dashboard" in content
    assert "git diff --cached --quiet" in content
    assert "notifier" not in content
    assert not (PROJECT_ROOT / "src" / "notifier.py").exists()
