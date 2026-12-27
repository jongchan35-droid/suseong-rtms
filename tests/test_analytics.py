from __future__ import annotations

from pathlib import Path

import pytest

from src.analytics import compute_analytics
from src.collectors import AptTradeCollector
from src.diff_engine import apply_diff

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_median_diff_and_new_high_exclude_direct_and_canceled_trades() -> None:
    collector = AptTradeCollector(api_key="test_key")
    day1_raw, _ = collector.parse_response(
        (FIXTURES_DIR / "apt_trade_day1.xml").read_text(encoding="utf-8"),
        lawd_cd="27260",
        deal_ymd="202612",
    )
    day2_raw, _ = collector.parse_response(
        (FIXTURES_DIR / "apt_trade_day2.xml").read_text(encoding="utf-8"),
        lawd_cd="27260",
        deal_ymd="202612",
    )

    snap1 = apply_diff({}, day1_raw, run_date="2026-12-26")
    snap2 = apply_diff(snap1, day2_raw, run_date="2026-12-27")
    compute_analytics(snap2)

    # 범어센트럴푸르지오 84㎡(±2㎡) 정상 중개거래 모수: 100000, 110000, 120000 (3건)
    # 직거래 130000은 모수에서 제외되므로 중윗값 = 110000, 신고가 기준 최대가 = 120000
    beomeo_120k = next(
        r for r in snap2.values() if r.apt_nm == "범어센트럴푸르지오" and r.deal_amount == 120000
    )
    assert beomeo_120k.analytics.comparable_count == 3
    assert beomeo_120k.analytics.median_price == 110000.0
    assert beomeo_120k.analytics.diff_from_median_pct == pytest.approx(9.09, abs=0.01)
    assert beomeo_120k.analytics.is_new_high is True

    # 직거래 130000은 중개거래 기준 중윗값(110000) 대비 등락률은 계산되지만 신고가는 False
    beomeo_direct = next(
        r for r in snap2.values() if r.apt_nm == "범어센트럴푸르지오" and r.is_direct_deal
    )
    assert beomeo_direct.analytics.comparable_count == 3
    assert beomeo_direct.analytics.median_price == 110000.0
    assert beomeo_direct.analytics.diff_from_median_pct == pytest.approx(18.18, abs=0.01)
    assert beomeo_direct.analytics.is_new_high is False

    # 동일 단지라도 114.50㎡는 ±2㎡ 밖이므로 별도 그룹(표본 1건 → 신고가 False)
    beomeo_large = next(
        r for r in snap2.values() if r.apt_nm == "범어센트럴푸르지오" and r.exclu_use_ar == 114.50
    )
    assert beomeo_large.analytics.comparable_count == 1
    assert beomeo_large.analytics.median_price == 165000.0
    assert beomeo_large.analytics.diff_from_median_pct == 0.0
    assert beomeo_large.analytics.is_new_high is False

    # 해제된 거래만 존재하는 단지(수성롯데캐슬더퍼스트)는 정상 중개거래 모수 0건
    lotte_canceled = next(r for r in snap2.values() if r.apt_nm == "수성롯데캐슬더퍼스트")
    assert lotte_canceled.is_canceled is True
    assert lotte_canceled.analytics.comparable_count == 0
    assert lotte_canceled.analytics.median_price is None
    assert lotte_canceled.analytics.diff_from_median_pct is None
    assert lotte_canceled.analytics.is_new_high is False
