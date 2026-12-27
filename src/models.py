from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class RawTrade:
    """API에서 파싱한 단일 실거래 원본 레코드."""

    property_type: str
    lawd_cd: str
    deal_ymd: str
    deal_date: str
    umd_nm: str
    apt_nm: str
    jibun: str
    build_year: int | None
    exclu_use_ar: float
    floor: int
    deal_amount: int
    dealing_type: str
    is_direct_deal: bool
    is_canceled: bool
    cancel_deal_day: str | None
    registration_date: str | None
    apt_dong: str | None = None


@dataclass
class TradeAnalytics:
    """동일 단지·유사 면적(±2㎡) 중개거래(미해제) 기준 파생 지표."""

    comparable_count: int = 0
    median_price: float | None = None
    diff_from_median_pct: float | None = None
    is_new_high: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> TradeAnalytics:
        if not data:
            return cls()
        return cls(
            comparable_count=int(data.get("comparable_count", 0)),
            median_price=data.get("median_price"),
            diff_from_median_pct=data.get("diff_from_median_pct"),
            is_new_high=bool(data.get("is_new_high", False)),
        )


@dataclass
class TradeRecord:
    """누적 스냅샷(data/trades.json)에 저장되는 단일 거래 레코드."""

    trade_id: str
    property_type: str
    lawd_cd: str
    deal_ymd: str
    deal_date: str
    umd_nm: str
    apt_nm: str
    jibun: str
    build_year: int | None
    exclu_use_ar: float
    floor: int
    deal_amount: int
    dealing_type: str
    is_direct_deal: bool
    is_canceled: bool
    cancel_deal_day: str | None
    registration_date: str | None
    status: str  # "new" | "canceled" | "unchanged"
    first_seen_at: str
    last_seen_at: str
    canceled_detected_at: str | None = None
    apt_dong: str | None = None
    analytics: TradeAnalytics = field(default_factory=TradeAnalytics)
    matched_watchlist: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["analytics"] = self.analytics.to_dict()
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TradeRecord:
        return cls(
            trade_id=str(data["trade_id"]),
            property_type=str(data.get("property_type", "apt_trade")),
            lawd_cd=str(data["lawd_cd"]),
            deal_ymd=str(data["deal_ymd"]),
            deal_date=str(data["deal_date"]),
            umd_nm=str(data["umd_nm"]),
            apt_nm=str(data["apt_nm"]),
            jibun=str(data.get("jibun", "")),
            build_year=data.get("build_year"),
            exclu_use_ar=float(data["exclu_use_ar"]),
            floor=int(data["floor"]),
            deal_amount=int(data["deal_amount"]),
            dealing_type=str(data.get("dealing_type", "미상")),
            is_direct_deal=bool(data.get("is_direct_deal", False)),
            is_canceled=bool(data.get("is_canceled", False)),
            cancel_deal_day=data.get("cancel_deal_day"),
            registration_date=data.get("registration_date"),
            status=str(data.get("status", "unchanged")),
            first_seen_at=str(data["first_seen_at"]),
            last_seen_at=str(data.get("last_seen_at", data["first_seen_at"])),
            canceled_detected_at=data.get("canceled_detected_at"),
            apt_dong=data.get("apt_dong"),
            analytics=TradeAnalytics.from_dict(data.get("analytics")),
            matched_watchlist=bool(data.get("matched_watchlist", False)),
        )


@dataclass
class FilterConfig:
    """관심 거래 필터 설정 (config/filter_config.json)."""

    lawd_cd: str = "27260"
    region_name: str = "대구광역시 수성구"
    target_dongs: list[str] = field(default_factory=list)
    apt_name_keywords: list[str] = field(default_factory=list)
    min_area_m2: float | None = None
    max_area_m2: float | None = None
    min_price_10k: int | None = None
    max_price_10k: int | None = None
    exclude_direct_deal: bool = False
    include_canceled: bool = True


@dataclass
class SnapshotMetadata:
    """스냅샷 메타데이터."""

    lawd_cd: str
    region_name: str
    source: str
    last_updated_at: str
    last_run_date: str
    fetched_months: list[str]
    total_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SnapshotMetadata:
        return cls(
            lawd_cd=str(data.get("lawd_cd", "27260")),
            region_name=str(data.get("region_name", "대구광역시 수성구")),
            source=str(data.get("source", "RTMSDataSvcAptTradeDev")),
            last_updated_at=str(data.get("last_updated_at", "")),
            last_run_date=str(data.get("last_run_date", "")),
            fetched_months=list(data.get("fetched_months", [])),
            total_count=int(data.get("total_count", 0)),
        )


@dataclass
class Snapshot:
    """data/trades.json 전체 구조."""

    metadata: SnapshotMetadata
    trades: dict[str, TradeRecord] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "metadata": self.metadata.to_dict(),
            "trades": {
                trade_id: record.to_dict()
                for trade_id, record in sorted(self.trades.items())
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Snapshot:
        metadata = SnapshotMetadata.from_dict(data.get("metadata", {}))
        raw_trades = data.get("trades", {})
        trades = {
            trade_id: TradeRecord.from_dict(record_dict)
            for trade_id, record_dict in raw_trades.items()
        }
        return cls(metadata=metadata, trades=trades)
