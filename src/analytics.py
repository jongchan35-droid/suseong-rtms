from __future__ import annotations

import statistics
from collections import defaultdict

from src.models import TradeAnalytics, TradeRecord

AREA_TOLERANCE_M2 = 2.0
FLOAT_EPSILON = 1e-9


def _is_eligible_baseline(record: TradeRecord) -> bool:
    """중윗값·신고가 기준 모수에 포함 가능한 정상 중개거래인지 판별한다."""
    return (
        record.dealing_type == "중개거래"
        and not record.is_direct_deal
        and not record.is_canceled
    )


def compute_analytics(
    trades: dict[str, TradeRecord],
    *,
    area_tolerance_m2: float = AREA_TOLERANCE_M2,
) -> None:
    """동일 단지·유사 면적(±2㎡)의 중개거래(해제 제외) 기준 중윗값·등락률·신고가 여부를 계산한다."""
    baseline_by_complex: dict[tuple[str, str], list[TradeRecord]] = defaultdict(list)

    for record in trades.values():
        if _is_eligible_baseline(record):
            baseline_by_complex[(record.umd_nm, record.apt_nm)].append(record)

    for record in trades.values():
        complex_key = (record.umd_nm, record.apt_nm)
        candidates = baseline_by_complex.get(complex_key, [])
        comparable_prices = [
            cand.deal_amount
            for cand in candidates
            if abs(cand.exclu_use_ar - record.exclu_use_ar) <= area_tolerance_m2 + FLOAT_EPSILON
        ]

        comparable_count = len(comparable_prices)
        if comparable_count == 0:
            record.analytics = TradeAnalytics(
                comparable_count=0,
                median_price=None,
                diff_from_median_pct=None,
                is_new_high=False,
            )
            continue

        median_price = float(statistics.median(comparable_prices))
        if median_price > 0:
            diff_pct = round(((record.deal_amount - median_price) / median_price) * 100.0, 2)
        else:
            diff_pct = None

        max_price = max(comparable_prices)
        is_new_high = bool(
            _is_eligible_baseline(record)
            and comparable_count >= 2
            and record.deal_amount >= max_price
        )

        record.analytics = TradeAnalytics(
            comparable_count=comparable_count,
            median_price=round(median_price, 2),
            diff_from_median_pct=diff_pct,
            is_new_high=is_new_high,
        )
