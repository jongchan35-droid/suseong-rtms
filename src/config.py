from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from src.models import FilterConfig

DEFAULT_LAWD_CD = "27260"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "filter_config.json"
DEFAULT_TRADES_PATH = PROJECT_ROOT / "data" / "trades.json"
DEFAULT_SUMMARY_PATH = PROJECT_ROOT / "data" / "latest_summary.json"
DEFAULT_LOGS_DIR = PROJECT_ROOT / "logs"


def load_api_key(env_path: Path | None = None) -> str:
    """환경변수 또는 .env 파일에서 DATA_GO_KR_API_KEY(Decoding 키)를 로드한다."""
    if env_path is not None:
        load_dotenv(dotenv_path=env_path, override=False)
    else:
        load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=False)

    api_key = os.getenv("DATA_GO_KR_API_KEY", "").strip()
    if not api_key or api_key == "your_decoding_api_key_here":
        raise ValueError(
            "DATA_GO_KR_API_KEY가 설정되지 않았습니다. .env 파일 또는 환경변수를 확인하세요."
        )
    return api_key


def load_filter_config(config_path: Path = DEFAULT_CONFIG_PATH) -> FilterConfig:
    """관심 필터 설정 파일(config/filter_config.json)을 로드한다."""
    if not config_path.exists():
        return FilterConfig()

    with config_path.open("r", encoding="utf-8") as fp:
        raw = json.load(fp)

    area_cfg = raw.get("area_m2") or {}
    price_cfg = raw.get("price_10k") or {}

    return FilterConfig(
        lawd_cd=str(raw.get("lawd_cd", DEFAULT_LAWD_CD)),
        region_name=str(raw.get("region_name", "대구광역시 수성구")),
        target_dongs=[str(d).strip() for d in raw.get("target_dongs", []) if str(d).strip()],
        apt_name_keywords=[
            str(k).strip() for k in raw.get("apt_name_keywords", []) if str(k).strip()
        ],
        min_area_m2=float(area_cfg["min"]) if area_cfg.get("min") is not None else None,
        max_area_m2=float(area_cfg["max"]) if area_cfg.get("max") is not None else None,
        min_price_10k=int(price_cfg["min"]) if price_cfg.get("min") is not None else None,
        max_price_10k=int(price_cfg["max"]) if price_cfg.get("max") is not None else None,
        exclude_direct_deal=bool(raw.get("exclude_direct_deal", False)),
        include_canceled=bool(raw.get("include_canceled", True)),
    )


def compute_target_months(base_date: date, backfill_months: int | None = None) -> list[str]:
    """실행 기준일로부터 조회할 YYYYMM 목록(오름차순)을 계산한다.

    - backfill_months is None: 기본(daily) 모드 — 직전월 + 당월 (2개월)
    - backfill_months >= 1: 실행월 포함 최근 N개월
    """
    month_count = 2 if backfill_months is None else backfill_months
    if month_count < 1:
        raise ValueError("backfill_months는 1 이상의 정수여야 합니다.")

    total_months_index = base_date.year * 12 + (base_date.month - 1)
    months: list[str] = []
    for offset in range(month_count - 1, -1, -1):
        idx = total_months_index - offset
        year, month0 = divmod(idx, 12)
        months.append(f"{year:04d}{month0 + 1:02d}")
    return months
