from __future__ import annotations

import hashlib
from dataclasses import replace
from typing import Iterable

from src.models import RawTrade, TradeAnalytics, TradeRecord


def generate_trade_id(trade: RawTrade) -> str:
    """고유 거래 키(SHA-256 앞 24자)를 생성한다.

    계약일+법정동+아파트명+전용면적+층+거래금액+지번 조합을 사용하며,
    해제 여부·해제사유발생일·등기일자는 제외하여 동일 거래의 상태 변화를 추적한다.
    """
    canonical = "|".join(
        [
            trade.deal_date.strip(),
            trade.umd_nm.strip(),
            trade.apt_nm.strip(),
            f"{trade.exclu_use_ar:.4f}",
            str(trade.floor),
            str(trade.deal_amount),
            trade.jibun.strip(),
        ]
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _merge_duplicate_raw_trade(existing: RawTrade, incoming: RawTrade) -> RawTrade:
    """동일 수집 배치 내 중복 trade_id 레코드를 병합한다.

    해제 정보·등기일자·동 정보·명확한 거래유형이 존재하는 쪽을 우선 반영한다.
    """
    is_canceled = existing.is_canceled or incoming.is_canceled
    cancel_deal_day = incoming.cancel_deal_day or existing.cancel_deal_day
    registration_date = incoming.registration_date or existing.registration_date
    apt_dong = incoming.apt_dong or existing.apt_dong

    if existing.dealing_type == "미상" and incoming.dealing_type != "미상":
        dealing_type = incoming.dealing_type
        is_direct_deal = incoming.is_direct_deal
    else:
        dealing_type = existing.dealing_type
        is_direct_deal = existing.is_direct_deal

    return replace(
        existing,
        dealing_type=dealing_type,
        is_direct_deal=is_direct_deal,
        is_canceled=is_canceled,
        cancel_deal_day=cancel_deal_day,
        registration_date=registration_date,
        apt_dong=apt_dong,
    )


def deduplicate_raw_trades(raw_trades: Iterable[RawTrade]) -> dict[str, RawTrade]:
    """수집된 RawTrade 목록에서 trade_id 기준 중복을 병합해 dict로 반환한다."""
    deduped: dict[str, RawTrade] = {}
    for trade in raw_trades:
        trade_id = generate_trade_id(trade)
        if trade_id in deduped:
            deduped[trade_id] = _merge_duplicate_raw_trade(deduped[trade_id], trade)
        else:
            deduped[trade_id] = trade
    return deduped


def apply_diff(
    previous_trades: dict[str, TradeRecord],
    incoming_trades: Iterable[RawTrade],
    *,
    run_date: str,
) -> dict[str, TradeRecord]:
    """기존 스냅샷과 신규 수집 결과를 비교·병합해 status 및 감지 일자를 갱신한다.

    - 'new': 이전 스냅샷에 없던 trade_id가 새로 발견됨 (first_seen_at = run_date)
    - 'canceled': 기존 스냅샷에서 미해제(False)였던 거래가 이번에 해제(True)로 전환됨
                  (canceled_detected_at = run_date)
    - 'unchanged': 기존 거래와 해제 상태 변화가 없거나, 과거 누적 유지 건
    """
    merged: dict[str, TradeRecord] = {}
    for trade_id, prev in previous_trades.items():
        merged[trade_id] = TradeRecord(
            trade_id=prev.trade_id,
            property_type=prev.property_type,
            lawd_cd=prev.lawd_cd,
            deal_ymd=prev.deal_ymd,
            deal_date=prev.deal_date,
            umd_nm=prev.umd_nm,
            apt_nm=prev.apt_nm,
            jibun=prev.jibun,
            build_year=prev.build_year,
            exclu_use_ar=prev.exclu_use_ar,
            floor=prev.floor,
            deal_amount=prev.deal_amount,
            dealing_type=prev.dealing_type,
            is_direct_deal=prev.is_direct_deal,
            is_canceled=prev.is_canceled,
            cancel_deal_day=prev.cancel_deal_day,
            registration_date=prev.registration_date,
            status="unchanged",
            first_seen_at=prev.first_seen_at,
            last_seen_at=prev.last_seen_at,
            canceled_detected_at=prev.canceled_detected_at,
            apt_dong=prev.apt_dong,
            analytics=TradeAnalytics(),
            matched_watchlist=False,
        )

    incoming_map = deduplicate_raw_trades(incoming_trades)

    for trade_id, raw in incoming_map.items():
        prev = merged.get(trade_id)
        if prev is None:
            merged[trade_id] = TradeRecord(
                trade_id=trade_id,
                property_type=raw.property_type,
                lawd_cd=raw.lawd_cd,
                deal_ymd=raw.deal_ymd,
                deal_date=raw.deal_date,
                umd_nm=raw.umd_nm,
                apt_nm=raw.apt_nm,
                jibun=raw.jibun,
                build_year=raw.build_year,
                exclu_use_ar=raw.exclu_use_ar,
                floor=raw.floor,
                deal_amount=raw.deal_amount,
                dealing_type=raw.dealing_type,
                is_direct_deal=raw.is_direct_deal,
                is_canceled=raw.is_canceled,
                cancel_deal_day=raw.cancel_deal_day,
                registration_date=raw.registration_date,
                status="new",
                first_seen_at=run_date,
                last_seen_at=run_date,
                canceled_detected_at=run_date if raw.is_canceled else None,
                apt_dong=raw.apt_dong,
                analytics=TradeAnalytics(),
                matched_watchlist=False,
            )
            continue

        newly_canceled = (not prev.is_canceled) and raw.is_canceled
        is_canceled = prev.is_canceled or raw.is_canceled
        cancel_deal_day = raw.cancel_deal_day or prev.cancel_deal_day
        registration_date = raw.registration_date or prev.registration_date
        apt_dong = raw.apt_dong or prev.apt_dong

        if prev.dealing_type == "미상" and raw.dealing_type != "미상":
            dealing_type = raw.dealing_type
            is_direct_deal = raw.is_direct_deal
        else:
            dealing_type = prev.dealing_type
            is_direct_deal = prev.is_direct_deal

        merged[trade_id] = TradeRecord(
            trade_id=trade_id,
            property_type=prev.property_type,
            lawd_cd=prev.lawd_cd,
            deal_ymd=prev.deal_ymd,
            deal_date=prev.deal_date,
            umd_nm=prev.umd_nm,
            apt_nm=prev.apt_nm,
            jibun=prev.jibun,
            build_year=raw.build_year if raw.build_year is not None else prev.build_year,
            exclu_use_ar=prev.exclu_use_ar,
            floor=prev.floor,
            deal_amount=prev.deal_amount,
            dealing_type=dealing_type,
            is_direct_deal=is_direct_deal,
            is_canceled=is_canceled,
            cancel_deal_day=cancel_deal_day,
            registration_date=registration_date,
            status="canceled" if newly_canceled else "unchanged",
            first_seen_at=prev.first_seen_at,
            last_seen_at=run_date,
            canceled_detected_at=run_date if newly_canceled else prev.canceled_detected_at,
            apt_dong=apt_dong,
            analytics=TradeAnalytics(),
            matched_watchlist=False,
        )

    return merged
