from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from src.collectors import AptTradeCollector
from src.config import compute_target_months, load_filter_config
from src.main import run_pipeline
from src.storage import load_snapshot

FIXTURES_DIR = Path(__file__).parent / "fixtures"


class RecordingCollector(AptTradeCollector):
    """호출된 (lawd_cd, deal_ymd) 목록을 기록하는 테스트용 수집기."""

    def __init__(self, xml_by_month: dict[str, str]) -> None:
        super().__init__(api_key="test_key")
        self.xml_by_month = xml_by_month
        self.requested_months: list[tuple[str, str]] = []

    def fetch_month(self, lawd_cd: str, deal_ymd: str):
        self.requested_months.append((lawd_cd, deal_ymd))
        xml_text = self.xml_by_month.get(deal_ymd)
        if not xml_text:
            return []
        trades, _ = self.parse_response(xml_text, lawd_cd=lawd_cd, deal_ymd=deal_ymd)
        return trades


def test_compute_target_months_daily_and_backfill() -> None:
    # 연도 경계(1월) daily 모드: 직전년 12월 + 당월 1월
    assert compute_target_months(date(2026, 1, 15)) == ["202512", "202601"]
    # 일반월 daily 모드: 직전월 + 당월
    assert compute_target_months(date(2026, 12, 27)) == ["202611", "202612"]
    # 6개월 백필 모드
    assert compute_target_months(date(2026, 3, 10), backfill_months=6) == [
        "202510",
        "202511",
        "202512",
        "202601",
        "202602",
        "202603",
    ]


def test_filter_config_and_pipeline_backfill(tmp_path: Path) -> None:
    config_path = tmp_path / "filter_config.json"
    config_path.write_text(
        json.dumps(
            {
                "lawd_cd": "27260",
                "region_name": "대구광역시 수성구",
                "target_dongs": ["범어동", "수성동"],
                "apt_name_keywords": ["푸르지오", "롯데캐슬"],
                "area_m2": {"min": 80.0, "max": 90.0},
                "price_10k": {"min": 80000, "max": 125000},
                "exclude_direct_deal": True,
                "include_canceled": True,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    cfg = load_filter_config(config_path)
    assert cfg.lawd_cd == "27260"
    assert cfg.exclude_direct_deal is True

    trades_path = tmp_path / "data" / "trades.json"
    summary_path = tmp_path / "data" / "latest_summary.json"
    logs_dir = tmp_path / "logs"

    day2_xml = (FIXTURES_DIR / "apt_trade_day2.xml").read_text(encoding="utf-8")
    collector = RecordingCollector({"202612": day2_xml})

    exit_code = run_pipeline(
        base_date=date(2026, 12, 27),
        backfill_months=3,
        config_path=config_path,
        trades_path=trades_path,
        summary_path=summary_path,
        logs_dir=logs_dir,
        collector=collector,
    )

    assert exit_code == 0
    assert collector.requested_months == [
        ("27260", "202610"),
        ("27260", "202611"),
        ("27260", "202612"),
    ]

    snapshot = load_snapshot(trades_path)
    assert snapshot is not None

    matched = [r for r in snapshot.trades.values() if r.matched_watchlist]
    # 조건 부합: 범어센트럴푸르지오 100k/110k/120k (3건) + 수성롯데캐슬더퍼스트 82k(해제 포함, 1건) = 4건
    # 제외: 직거래 130k, 대형 114.5㎡(165k), 시지동(동/키워드 불일치), 파동(동 불일치)
    assert len(matched) == 4
    assert all(not r.is_direct_deal for r in matched)

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["counts"]["total_accumulated"] == 8
    assert summary["counts"]["watchlist_total"] == 4
    assert (logs_dir / "2026-12-27.log").exists()
