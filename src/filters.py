from __future__ import annotations

from src.models import FilterConfig, TradeRecord


def matches_filter(record: TradeRecord, config: FilterConfig) -> bool:
    """단일 거래 레코드가 관심 필터 조건(config/filter_config.json)에 부합하는지 판별한다."""
    if config.target_dongs:
        if not any(
            record.umd_nm == dong or record.umd_nm.startswith(dong)
            for dong in config.target_dongs
        ):
            return False

    if config.apt_name_keywords:
        apt_lower = record.apt_nm.lower()
        if not any(keyword.lower() in apt_lower for keyword in config.apt_name_keywords):
            return False

    if config.min_area_m2 is not None and record.exclu_use_ar < config.min_area_m2:
        return False
    if config.max_area_m2 is not None and record.exclu_use_ar > config.max_area_m2:
        return False

    if config.min_price_10k is not None and record.deal_amount < config.min_price_10k:
        return False
    if config.max_price_10k is not None and record.deal_amount > config.max_price_10k:
        return False

    if config.exclude_direct_deal and record.is_direct_deal:
        return False

    if not config.include_canceled and record.is_canceled:
        return False

    return True


def apply_watchlist_filter(
    trades: dict[str, TradeRecord],
    config: FilterConfig,
) -> list[TradeRecord]:
    """모든 거래에 matched_watchlist 플래그를 반영하고 일치 목록을 반환한다."""
    matched: list[TradeRecord] = []
    for record in trades.values():
        is_matched = matches_filter(record, config)
        record.matched_watchlist = is_matched
        if is_matched:
            matched.append(record)
    return matched
