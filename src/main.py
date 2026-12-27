from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.analytics import compute_analytics
from src.collectors import BaseCollector, CollectorError, create_collector
from src.config import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_LOGS_DIR,
    DEFAULT_SUMMARY_PATH,
    DEFAULT_TRADES_PATH,
    compute_target_months,
    load_api_key,
    load_filter_config,
)
from src.diff_engine import apply_diff
from src.filters import apply_watchlist_filter
from src.models import RawTrade, Snapshot, SnapshotMetadata, TradeRecord
from src.storage import load_snapshot, save_snapshot, save_summary

KST = timezone(timedelta(hours=9))
logger = logging.getLogger(__name__)


def configure_logging(logs_dir: Path, run_date: str) -> Path:
    """일별 로그 파일(logs/YYYY-MM-DD.log)과 콘솔 로거를 설정한다."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"{run_date}.log"

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler(sys.stderr)
    stream_handler.setFormatter(formatter)

    root_logger.addHandler(file_handler)
    root_logger.addHandler(stream_handler)
    return log_path


def _build_summary(
    *,
    run_date: str,
    now_iso: str,
    mode: str,
    lawd_cd: str,
    region_name: str,
    fetched_months: list[str],
    fetched_raw_count: int,
    trades: dict[str, TradeRecord],
) -> dict[str, Any]:
    new_trades = [r for r in trades.values() if r.status == "new"]
    canceled_trades = [r for r in trades.values() if r.status == "canceled"]
    watchlist_trades = [r for r in trades.values() if r.matched_watchlist]
    watchlist_new = [r for r in new_trades if r.matched_watchlist]
    watchlist_canceled = [r for r in canceled_trades if r.matched_watchlist]

    def _brief(r: TradeRecord) -> dict[str, Any]:
        return {
            "trade_id": r.trade_id,
            "deal_date": r.deal_date,
            "umd_nm": r.umd_nm,
            "apt_nm": r.apt_nm,
            "exclu_use_ar": r.exclu_use_ar,
            "floor": r.floor,
            "deal_amount": r.deal_amount,
            "dealing_type": r.dealing_type,
            "is_canceled": r.is_canceled,
            "cancel_deal_day": r.cancel_deal_day,
            "status": r.status,
            "matched_watchlist": r.matched_watchlist,
            "analytics": r.analytics.to_dict(),
        }

    return {
        "run_date": run_date,
        "updated_at": now_iso,
        "mode": mode,
        "lawd_cd": lawd_cd,
        "region_name": region_name,
        "fetched_months": fetched_months,
        "counts": {
            "fetched_raw": fetched_raw_count,
            "total_accumulated": len(trades),
            "new": len(new_trades),
            "canceled": len(canceled_trades),
            "watchlist_total": len(watchlist_trades),
            "watchlist_new": len(watchlist_new),
            "watchlist_canceled": len(watchlist_canceled),
        },
        "new_trades": [_brief(r) for r in sorted(new_trades, key=lambda x: x.deal_date, reverse=True)],
        "canceled_trades": [
            _brief(r) for r in sorted(canceled_trades, key=lambda x: x.deal_date, reverse=True)
        ],
    }


def run_pipeline(
    *,
    base_date: date | None = None,
    backfill_months: int | None = None,
    lawd_cd: str | None = None,
    property_type: str = "apt_trade",
    config_path: Path = DEFAULT_CONFIG_PATH,
    trades_path: Path = DEFAULT_TRADES_PATH,
    summary_path: Path = DEFAULT_SUMMARY_PATH,
    logs_dir: Path = DEFAULT_LOGS_DIR,
    collector: BaseCollector | None = None,
) -> int:
    """실거래가 수집 → 변동 감지 → 파생지표 계산 → 필터 적용 → 원자적 저장 파이프라인을 실행한다.

    API 호출이 한 번이라도 최종 실패하면 기존 trades.json을 덮어쓰지 않고 exit code 1을 반환한다.
    """
    now_kst = datetime.now(KST)
    effective_date = base_date or now_kst.date()
    run_date_str = effective_date.isoformat()
    mode = f"backfill({backfill_months}m)" if backfill_months is not None else "daily"

    configure_logging(logs_dir=logs_dir, run_date=run_date_str)

    try:
        filter_cfg = load_filter_config(config_path)
        target_lawd_cd = (lawd_cd or filter_cfg.lawd_cd).strip()
        target_months = compute_target_months(effective_date, backfill_months=backfill_months)

        if collector is None:
            api_key = load_api_key()
            collector = create_collector(property_type=property_type, api_key=api_key)

        logger.info(
            "실행 시작: mode=%s property_type=%s lawd_cd=%s months=%s",
            mode,
            property_type,
            target_lawd_cd,
            ",".join(target_months),
        )

        # 모든 대상 월 수집을 먼저 완료해, 중간 실패 시 기존 스냅샷 파일이 절대 오염되지 않도록 보호
        collected_raw: list[RawTrade] = []
        for ymd in target_months:
            month_trades = collector.fetch_month(lawd_cd=target_lawd_cd, deal_ymd=ymd)
            collected_raw.extend(month_trades)

        previous_snapshot = load_snapshot(trades_path)
        previous_trades = previous_snapshot.trades if previous_snapshot else {}

        merged_trades = apply_diff(
            previous_trades=previous_trades,
            incoming_trades=collected_raw,
            run_date=run_date_str,
        )
        compute_analytics(merged_trades)
        apply_watchlist_filter(merged_trades, filter_cfg)

        now_iso = now_kst.isoformat(timespec="seconds")
        new_snapshot = Snapshot(
            metadata=SnapshotMetadata(
                lawd_cd=target_lawd_cd,
                region_name=filter_cfg.region_name,
                source=collector.source_name,
                last_updated_at=now_iso,
                last_run_date=run_date_str,
                fetched_months=target_months,
                total_count=len(merged_trades),
            ),
            trades=merged_trades,
        )

        save_snapshot(trades_path, new_snapshot)

        summary = _build_summary(
            run_date=run_date_str,
            now_iso=now_iso,
            mode=mode,
            lawd_cd=target_lawd_cd,
            region_name=filter_cfg.region_name,
            fetched_months=target_months,
            fetched_raw_count=len(collected_raw),
            trades=merged_trades,
        )
        save_summary(summary_path, summary)

        counts = summary["counts"]
        logger.info(
            "실행 완료: 누적=%d건, 신규=%d건(관심 %d건), 해제=%d건(관심 %d건)",
            counts["total_accumulated"],
            counts["new"],
            counts["watchlist_new"],
            counts["canceled"],
            counts["watchlist_canceled"],
        )
        return 0

    except (CollectorError, ValueError, OSError) as exc:
        logger.error(
            "파이프라인 실패 (기존 %s 보존, exit code 1): %s",
            trades_path.name,
            exc,
        )
        return 1


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="대구 수성구 부동산 실거래가 자동 수집 및 변동 추적기"
    )
    parser.add_argument(
        "--backfill-months",
        type=int,
        default=None,
        help="초기 백필 개월 수 (미지정 시 기본 daily 모드: 직전월+당월 2개월 조회)",
    )
    parser.add_argument(
        "--base-date",
        type=str,
        default=None,
        help="실행 기준일 YYYY-MM-DD (미지정 시 오늘 날짜 KST)",
    )
    parser.add_argument(
        "--lawd-cd",
        type=str,
        default=None,
        help="법정동 5자리 지역코드 (기본값: config/filter_config.json의 27260)",
    )
    parser.add_argument(
        "--property-type",
        type=str,
        default="apt_trade",
        help="수집기 유형 (기본값: apt_trade)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="관심 필터 설정 JSON 경로",
    )
    parser.add_argument(
        "--trades-path",
        type=Path,
        default=DEFAULT_TRADES_PATH,
        help="누적 스냅샷 JSON 경로",
    )
    parser.add_argument(
        "--summary-path",
        type=Path,
        default=DEFAULT_SUMMARY_PATH,
        help="실행 요약 JSON 경로",
    )
    parser.add_argument(
        "--logs-dir",
        type=Path,
        default=DEFAULT_LOGS_DIR,
        help="로그 디렉터리 경로",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    parsed_base_date = date.fromisoformat(args.base_date) if args.base_date else None
    return run_pipeline(
        base_date=parsed_base_date,
        backfill_months=args.backfill_months,
        lawd_cd=args.lawd_cd,
        property_type=args.property_type,
        config_path=args.config,
        trades_path=args.trades_path,
        summary_path=args.summary_path,
        logs_dir=args.logs_dir,
    )


if __name__ == "__main__":
    sys.exit(main())
