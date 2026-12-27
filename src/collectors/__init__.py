from __future__ import annotations

from typing import Any

from src.collectors.apt_trade import AptTradeCollector
from src.collectors.base import BaseCollector, CollectorError, normalize_service_key

COLLECTOR_REGISTRY: dict[str, type[BaseCollector]] = {
    AptTradeCollector.property_type: AptTradeCollector,
    # 추후 플러그인 확장 예시:
    # "apt_rent": AptRentCollector,
    # "officetel_trade": OfficetelTradeCollector,
    # "rh_trade": RowHouseTradeCollector,
}


def register_collector(collector_cls: type[BaseCollector]) -> None:
    """새 실거래가 API 수집기 플러그인을 등록한다."""
    if not collector_cls.property_type:
        raise ValueError("collector_cls.property_type은 비어 있을 수 없습니다.")
    COLLECTOR_REGISTRY[collector_cls.property_type] = collector_cls


def create_collector(property_type: str, api_key: str, **kwargs: Any) -> BaseCollector:
    """등록된 property_type에 해당하는 수집기 인스턴스를 생성한다."""
    collector_cls = COLLECTOR_REGISTRY.get(property_type)
    if collector_cls is None:
        supported = ", ".join(sorted(COLLECTOR_REGISTRY))
        raise ValueError(
            f"지원하지 않는 수집기 유형입니다: {property_type} (지원 목록: {supported})"
        )
    return collector_cls(api_key=api_key, **kwargs)


__all__ = [
    "AptTradeCollector",
    "BaseCollector",
    "COLLECTOR_REGISTRY",
    "CollectorError",
    "create_collector",
    "normalize_service_key",
    "register_collector",
]
