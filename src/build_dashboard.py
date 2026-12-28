from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.analytics import compute_analytics
from src.config import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_TRADES_PATH,
    PROJECT_ROOT,
    load_filter_config,
)
from src.diff_engine import apply_diff
from src.filters import apply_watchlist_filter
from src.generate_icons import generate_pwa_icons
from src.models import FilterConfig, RawTrade, Snapshot, SnapshotMetadata, TradeRecord
from src.storage import load_snapshot, save_json_atomic

KST = timezone(timedelta(hours=9))
DEFAULT_DOCS_DIR = PROJECT_ROOT / "docs"
TEMPLATES_DIR = PROJECT_ROOT / "src" / "templates"
DEFAULT_TEMPLATE_PATH = TEMPLATES_DIR / "dashboard.html"
DEFAULT_SW_TEMPLATE_PATH = TEMPLATES_DIR / "sw.js"
DEFAULT_MANIFEST_TEMPLATE_PATH = TEMPLATES_DIR / "manifest.webmanifest"


def _save_text_atomic(path: Path, content: str) -> None:
    """텍스트 파일(HTML/JS/Webmanifest)을 임시 파일 작성 후 os.replace로 원자적으로 저장한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    try:
        with tmp_path.open("w", encoding="utf-8") as fp:
            fp.write(content)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def _derive_build_version(
    last_updated_at: str,
    fallback_now: datetime,
    template_hash: str = "",
) -> str:
    """스냅샷 업데이트 시각과 템플릿 해시로부터 캐시 버스팅용 빌드 버전 문자열을 만든다."""
    digits = re.sub(r"\D", "", last_updated_at)[:14]
    base = digits if len(digits) >= 8 else fallback_now.strftime("%Y%m%d%H%M%S")
    return f"{base}-{template_hash}" if template_hash else base


def build_recent_7d_feed(
    trades_list: list[TradeRecord],
    last_run_date: str,
    *,
    days: int = 7,
) -> list[dict[str, Any]]:
    """최근 N일간 날짜별(first_seen_at / canceled_detected_at) 신규·해제 변동 피드를 생성한다."""
    end_date = date.fromisoformat(last_run_date)
    window_dates = [(end_date - timedelta(days=i)).isoformat() for i in range(days)]
    window_set = set(window_dates)

    events_by_date: dict[str, list[dict[str, Any]]] = {d: [] for d in window_dates}

    for rec in trades_list:
        seen_in_window = rec.first_seen_at in window_set
        cancel_in_window = (
            rec.canceled_detected_at is not None and rec.canceled_detected_at in window_set
        )

        if seen_in_window:
            events_by_date[rec.first_seen_at].append(
                {
                    "trade_id": rec.trade_id,
                    "event_type": "new",
                    "event_date": rec.first_seen_at,
                    "deal_date": rec.deal_date,
                    "deal_amount": rec.deal_amount,
                    "is_direct_deal": rec.is_direct_deal,
                    "is_canceled": rec.is_canceled,
                }
            )

        # 기존 거래가 이후 날짜에 해제 감지된 경우 해당 날짜에 해제 이벤트 추가
        if cancel_in_window and rec.canceled_detected_at != rec.first_seen_at:
            events_by_date[rec.canceled_detected_at].append(
                {
                    "trade_id": rec.trade_id,
                    "event_type": "canceled",
                    "event_date": rec.canceled_detected_at,
                    "deal_date": rec.deal_date,
                    "deal_amount": rec.deal_amount,
                    "is_direct_deal": rec.is_direct_deal,
                    "is_canceled": True,
                }
            )

    feed: list[dict[str, Any]] = []
    for d in window_dates:
        raw_items = events_by_date[d]
        is_today = d == last_run_date
        if not raw_items and not is_today:
            continue

        raw_items.sort(
            key=lambda x: (
                0 if x["event_type"] == "new" else 1,
                x["deal_date"],
                x["deal_amount"],
            ),
            reverse=False,
        )
        # 신규 우선, 그 안에서는 계약일·금액 내림차순
        raw_items.sort(
            key=lambda x: (
                0 if x["event_type"] == "new" else 1,
                -int(x["deal_date"].replace("-", "")),
                -int(x["deal_amount"]),
            )
        )

        new_items = [x for x in raw_items if x["event_type"] == "new"]
        new_clean_count = sum(
            1 for x in new_items if not x["is_direct_deal"] and not x["is_canceled"]
        )
        canceled_count = sum(1 for x in raw_items if x["event_type"] == "canceled")

        feed.append(
            {
                "date": d,
                "is_today": is_today,
                "new_count": len(new_items),
                "new_clean_count": new_clean_count,
                "canceled_count": canceled_count,
                "items": [
                    {
                        "trade_id": x["trade_id"],
                        "event_type": x["event_type"],
                        "event_date": x["event_date"],
                    }
                    for x in raw_items
                ],
            }
        )

    return feed


def build_dashboard_payload(
    snapshot: Snapshot,
    filter_cfg: FilterConfig,
    *,
    is_sample: bool = False,
    template_hash: str = "",
) -> dict[str, Any]:
    """스냅샷과 관심 필터 설정으로 대시보드용 JSON 페이로드를 생성한다."""
    now_kst = datetime.now(KST)
    last_run_date = snapshot.metadata.last_run_date or now_kst.date().isoformat()
    last_updated_at = snapshot.metadata.last_updated_at or now_kst.isoformat(timespec="seconds")
    build_version = _derive_build_version(last_updated_at, now_kst, template_hash=template_hash)

    # 최신 filter_config.json 기준으로 파생지표와 관심 매칭을 재반영
    trades_map: dict[str, TradeRecord] = {
        tid: TradeRecord.from_dict(rec.to_dict()) for tid, rec in snapshot.trades.items()
    }
    compute_analytics(trades_map)
    apply_watchlist_filter(trades_map, filter_cfg)

    trades_list = sorted(
        trades_map.values(),
        key=lambda r: (r.first_seen_at, r.deal_date, r.deal_amount),
        reverse=True,
    )

    new_trades = [r for r in trades_list if r.status == "new"]
    new_clean_count = sum(1 for r in new_trades if not r.is_direct_deal and not r.is_canceled)
    canceled_count = sum(1 for r in trades_list if r.status == "canceled")
    total_canceled_count = sum(1 for r in trades_list if r.is_canceled)

    run_date_obj = date.fromisoformat(last_run_date)
    cutoff_30d = (run_date_obj - timedelta(days=30)).isoformat()

    recent_30d = [r for r in trades_list if r.deal_date >= cutoff_30d]
    recent_30d_clean = [r for r in recent_30d if not r.is_direct_deal and not r.is_canceled]

    top_candidates = recent_30d_clean if recent_30d_clean else recent_30d
    top_trade = max(top_candidates, key=lambda r: r.deal_amount) if top_candidates else None

    recent_7d_feed = build_recent_7d_feed(trades_list, last_run_date=last_run_date, days=7)

    summary: dict[str, Any] = {
        "build_version": build_version,
        "lawd_cd": snapshot.metadata.lawd_cd or filter_cfg.lawd_cd,
        "region_name": snapshot.metadata.region_name or filter_cfg.region_name,
        "source": snapshot.metadata.source,
        "last_updated_at": last_updated_at,
        "last_run_date": last_run_date,
        "fetched_months": snapshot.metadata.fetched_months,
        "total_count": len(trades_list),
        "new_count": len(new_trades),
        "new_clean_count": new_clean_count,
        "canceled_count": canceled_count,
        "total_canceled_count": total_canceled_count,
        "recent_30d_from": cutoff_30d,
        "recent_30d_count": len(recent_30d),
        "recent_30d_clean_count": len(recent_30d_clean),
        "recent_30d_top_trade": (
            {
                "trade_id": top_trade.trade_id,
                "apt_nm": top_trade.apt_nm,
                "umd_nm": top_trade.umd_nm,
                "exclu_use_ar": top_trade.exclu_use_ar,
                "floor": top_trade.floor,
                "deal_amount": top_trade.deal_amount,
                "deal_date": top_trade.deal_date,
                "is_direct_deal": top_trade.is_direct_deal,
                "is_canceled": top_trade.is_canceled,
            }
            if top_trade is not None
            else None
        ),
        "is_sample": is_sample,
    }

    return {
        "summary": summary,
        "recent_7d_feed": recent_7d_feed,
        "filter_config": {
            "lawd_cd": filter_cfg.lawd_cd,
            "region_name": filter_cfg.region_name,
            "target_dongs": filter_cfg.target_dongs,
            "apt_name_keywords": filter_cfg.apt_name_keywords,
            "area_m2": {"min": filter_cfg.min_area_m2, "max": filter_cfg.max_area_m2},
            "price_10k": {"min": filter_cfg.min_price_10k, "max": filter_cfg.max_price_10k},
            "exclude_direct_deal": filter_cfg.exclude_direct_deal,
            "include_canceled": filter_cfg.include_canceled,
        },
        "trades": [r.to_dict() for r in trades_list],
    }


def generate_sample_snapshot(base_date: date | None = None) -> Snapshot:
    """로컬 미리보기용 대구 수성구 다일자 더미 스냅샷을 생성한다 (data/trades.json 미수정)."""
    today = base_date or datetime.now(KST).date()

    def _d(days_ago: int) -> str:
        return (today - timedelta(days=days_ago)).isoformat()

    def _ymd(days_ago: int) -> str:
        dt = today - timedelta(days=days_ago)
        return f"{dt.year:04d}{dt.month:02d}"

    def _raw(
        *,
        days_ago: int,
        umd_nm: str,
        apt_nm: str,
        jibun: str,
        build_year: int,
        area: float,
        floor: int,
        amount: int,
        dealing_type: str = "중개거래",
        is_canceled: bool = False,
        cancel_days_ago: int | None = None,
        reg_days_ago: int | None = None,
    ) -> RawTrade:
        return RawTrade(
            property_type="apt_trade",
            lawd_cd="27260",
            deal_ymd=_ymd(days_ago),
            deal_date=_d(days_ago),
            umd_nm=umd_nm,
            apt_nm=apt_nm,
            jibun=jibun,
            build_year=build_year,
            exclu_use_ar=area,
            floor=floor,
            deal_amount=amount,
            dealing_type=dealing_type,
            is_direct_deal=(dealing_type == "직거래"),
            is_canceled=is_canceled,
            cancel_deal_day=_d(cancel_days_ago) if cancel_days_ago is not None else None,
            registration_date=_d(reg_days_ago) if reg_days_ago is not None else None,
        )

    # 10일 전 기준 초기 백필
    batch_d10 = [
        _raw(days_ago=52, umd_nm="범어동", apt_nm="범어센트럴푸르지오", jibun="100-1", build_year=2019, area=84.95, floor=10, amount=104000, reg_days_ago=25),
        _raw(days_ago=41, umd_nm="범어동", apt_nm="범어센트럴푸르지오", jibun="100-1", build_year=2019, area=84.98, floor=15, amount=107500, reg_days_ago=16),
        _raw(days_ago=29, umd_nm="범어동", apt_nm="범어센트럴푸르지오", jibun="100-1", build_year=2019, area=84.95, floor=19, amount=110000, reg_days_ago=8),
        _raw(days_ago=45, umd_nm="범어동", apt_nm="두산위브더제니스", jibun="179", build_year=2009, area=129.93, floor=31, amount=168000, reg_days_ago=18),
        _raw(days_ago=38, umd_nm="만촌동", apt_nm="만촌삼정그린코아에듀파크", jibun="420-3", build_year=2019, area=84.92, floor=11, amount=86000, reg_days_ago=10),
        _raw(days_ago=35, umd_nm="수성동1가", apt_nm="수성롯데캐슬더퍼스트", jibun="613", build_year=2015, area=84.99, floor=14, amount=81000),
        _raw(days_ago=32, umd_nm="시지동", apt_nm="시지효성백년가약", jibun="310-2", build_year=2012, area=59.92, floor=8, amount=41500),
        _raw(days_ago=27, umd_nm="황금동", apt_nm="힐스테이트황금센트럴", jibun="844", build_year=2018, area=84.96, floor=20, amount=79000),
    ]
    trades = apply_diff({}, batch_d10, run_date=_d(10))

    # 5일 전 신규 발견
    batch_d5 = batch_d10 + [
        _raw(days_ago=21, umd_nm="범어동", apt_nm="범어센트럴푸르지오", jibun="100-1", build_year=2019, area=84.91, floor=7, amount=108500),
        _raw(days_ago=24, umd_nm="범어동", apt_nm="두산위브더제니스", jibun="179", build_year=2009, area=129.93, floor=38, amount=175000),
        _raw(days_ago=22, umd_nm="신매동", apt_nm="시지천마타운", jibun="560", build_year=1996, area=84.88, floor=9, amount=38500),
    ]
    trades = apply_diff(trades, batch_d5, run_date=_d(5))

    # 2일 전 신규 발견
    batch_d2 = batch_d5 + [
        _raw(days_ago=14, umd_nm="범어동", apt_nm="범어센트럴푸르지오", jibun="100-1", build_year=2019, area=84.95, floor=23, amount=113000),
        _raw(days_ago=19, umd_nm="만촌동", apt_nm="만촌삼정그린코아에듀파크", jibun="420-3", build_year=2019, area=84.97, floor=16, amount=89500),
        _raw(days_ago=12, umd_nm="수성동1가", apt_nm="수성롯데캐슬더퍼스트", jibun="613", build_year=2015, area=84.99, floor=18, amount=84500),
        _raw(days_ago=17, umd_nm="시지동", apt_nm="시지효성백년가약", jibun="310-2", build_year=2012, area=59.92, floor=12, amount=43000),
    ]
    trades = apply_diff(trades, batch_d2, run_date=_d(2))

    # 어제(1일 전) 신규 발견 + 직거래 1건
    batch_d1 = batch_d2 + [
        _raw(days_ago=11, umd_nm="범어동", apt_nm="범어센트럴푸르지오", jibun="100-1", build_year=2019, area=84.95, floor=5, amount=95000, dealing_type="직거래"),
        _raw(days_ago=10, umd_nm="황금동", apt_nm="힐스테이트황금센트럴", jibun="844", build_year=2018, area=84.96, floor=24, amount=81500),
    ]
    trades = apply_diff(trades, batch_d1, run_date=_d(1))

    # 오늘: 기존 1건 해제 감지 + 신규 6건(신고가·직거래·비관심동 포함)
    batch_today = [
        t for t in batch_d1
        if not (t.apt_nm == "수성롯데캐슬더퍼스트" and t.deal_amount == 84500)
    ] + [
        _raw(days_ago=12, umd_nm="수성동1가", apt_nm="수성롯데캐슬더퍼스트", jibun="613", build_year=2015, area=84.99, floor=18, amount=84500, is_canceled=True, cancel_days_ago=1),
        _raw(days_ago=6, umd_nm="범어동", apt_nm="범어센트럴푸르지오", jibun="100-1", build_year=2019, area=84.95, floor=27, amount=118500),
        _raw(days_ago=4, umd_nm="범어동", apt_nm="두산위브더제니스", jibun="179", build_year=2009, area=129.93, floor=45, amount=184000),
        _raw(days_ago=8, umd_nm="만촌동", apt_nm="만촌삼정그린코아에듀파크", jibun="420-3", build_year=2019, area=84.92, floor=21, amount=92000),
        _raw(days_ago=5, umd_nm="시지동", apt_nm="시지효성백년가약", jibun="310-2", build_year=2012, area=59.92, floor=11, amount=42500),
        _raw(days_ago=3, umd_nm="범어동", apt_nm="범어센트럴푸르지오", jibun="100-1", build_year=2019, area=84.95, floor=3, amount=91000, dealing_type="직거래"),
        _raw(days_ago=9, umd_nm="파동", apt_nm="수성못코오롱하늘채", jibun="118-2", build_year=2017, area=84.89, floor=13, amount=49500),
    ]
    trades = apply_diff(trades, batch_today, run_date=_d(0))

    fetched_months = sorted({r.deal_ymd for r in trades.values()})
    now_iso = datetime.now(KST).isoformat(timespec="seconds")

    return Snapshot(
        metadata=SnapshotMetadata(
            lawd_cd="27260",
            region_name="대구광역시 수성구",
            source="RTMSDataSvcAptTradeDev",
            last_updated_at=now_iso,
            last_run_date=today.isoformat(),
            fetched_months=fetched_months,
            total_count=len(trades),
        ),
        trades=trades,
    )


def build_dashboard(
    *,
    trades_path: Path = DEFAULT_TRADES_PATH,
    config_path: Path = DEFAULT_CONFIG_PATH,
    docs_dir: Path = DEFAULT_DOCS_DIR,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    sw_template_path: Path = DEFAULT_SW_TEMPLATE_PATH,
    manifest_template_path: Path = DEFAULT_MANIFEST_TEMPLATE_PATH,
    use_sample: bool = False,
    base_date: date | None = None,
    regenerate_icons: bool = False,
) -> tuple[Path, Path]:
    """PWA 정적 자산(index.html, dashboard_data.json, sw.js, manifest.webmanifest, icons)을 갱신한다."""
    filter_cfg = load_filter_config(config_path)

    if use_sample:
        snapshot = generate_sample_snapshot(base_date=base_date)
    else:
        loaded = load_snapshot(trades_path)
        if loaded is None:
            raise FileNotFoundError(
                f"스냅샷 파일을 찾을 수 없습니다: {trades_path}. "
                "먼저 `python -m src.main`을 실행하거나 `--sample` 옵션으로 미리보기를 생성하세요."
            )
        snapshot = loaded

    raw_template_html = template_path.read_text(encoding="utf-8")
    template_hash = hashlib.sha256(raw_template_html.encode("utf-8")).hexdigest()[:6]

    payload = build_dashboard_payload(
        snapshot,
        filter_cfg,
        is_sample=use_sample,
        template_hash=template_hash,
    )
    build_version = str(payload["summary"]["build_version"])

    data_out_path = docs_dir / "data" / "dashboard_data.json"
    html_out_path = docs_dir / "index.html"
    sw_out_path = docs_dir / "sw.js"
    manifest_out_path = docs_dir / "manifest.webmanifest"
    icons_dir = docs_dir / "icons"

    save_json_atomic(data_out_path, payload)

    template_html = raw_template_html.replace("__BUILD_VERSION__", build_version)
    _save_text_atomic(html_out_path, template_html)

    sw_js = sw_template_path.read_text(encoding="utf-8").replace(
        "__BUILD_VERSION__", build_version
    )
    _save_text_atomic(sw_out_path, sw_js)

    manifest_text = manifest_template_path.read_text(encoding="utf-8")
    _save_text_atomic(manifest_out_path, manifest_text)

    generate_pwa_icons(icons_dir, overwrite=regenerate_icons)

    return html_out_path, data_out_path


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="GitHub Pages용 PWA 실거래가 대시보드(docs/) 빌드"
    )
    parser.add_argument(
        "--trades-path",
        type=Path,
        default=DEFAULT_TRADES_PATH,
        help="입력 스냅샷 JSON 경로 (기본값: data/trades.json)",
    )
    parser.add_argument(
        "--config-path",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="관심 필터 설정 JSON 경로 (기본값: config/filter_config.json)",
    )
    parser.add_argument(
        "--docs-dir",
        type=Path,
        default=DEFAULT_DOCS_DIR,
        help="정적 PWA 대시보드 출력 디렉터리 (기본값: docs)",
    )
    parser.add_argument(
        "--sample",
        action="store_true",
        help="로컬 미리보기용 더미 데이터로 대시보드 생성 (data/trades.json 미수정)",
    )
    parser.add_argument(
        "--base-date",
        type=str,
        default=None,
        help="--sample 사용 시 기준 날짜 YYYY-MM-DD",
    )
    parser.add_argument(
        "--regenerate-icons",
        action="store_true",
        help="PNG 앱 아이콘(180/192/512) 강제 재생성",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    parsed_date = date.fromisoformat(args.base_date) if args.base_date else None

    try:
        html_path, data_path = build_dashboard(
            trades_path=args.trades_path,
            config_path=args.config_path,
            docs_dir=args.docs_dir,
            use_sample=args.sample,
            base_date=parsed_date,
            regenerate_icons=args.regenerate_icons,
        )
        mode_label = "샘플 더미 데이터" if args.sample else str(args.trades_path)
        print(f"PWA 대시보드 빌드 완료 ({mode_label})")
        print(f"  - HTML: {html_path}")
        print(f"  - DATA: {data_path}")
        print(f"  - PWA : {args.docs_dir / 'manifest.webmanifest'}, {args.docs_dir / 'sw.js'}, {args.docs_dir / 'icons/'}")
        return 0
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"대시보드 빌드 실패: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
