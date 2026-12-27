from __future__ import annotations

from datetime import date
from pathlib import Path

from src.collectors import AptTradeCollector, CollectorError
from src.diff_engine import apply_diff, deduplicate_raw_trades, generate_trade_id
from src.main import run_pipeline
from src.storage import load_snapshot

FIXTURES_DIR = Path(__file__).parent / "fixtures"


class StubCollector(AptTradeCollector):
    """테스트용 고정 XML 응답 수집기."""

    def __init__(self, responses_by_month: dict[str, str] | Exception) -> None:
        super().__init__(api_key="test_key")
        self._responses = responses_by_month

    def fetch_month(self, lawd_cd: str, deal_ymd: str):
        if isinstance(self._responses, Exception):
            raise self._responses
        xml_text = self._responses.get(deal_ymd)
        if xml_text is None:
            return []
        trades, _ = self.parse_response(xml_text, lawd_cd=lawd_cd, deal_ymd=deal_ymd)
        return trades


def test_dedup_and_trade_id_ignores_cancel_fields() -> None:
    collector = AptTradeCollector(api_key="test_key")
    day1_xml = (FIXTURES_DIR / "apt_trade_day1.xml").read_text(encoding="utf-8")
    day2_xml = (FIXTURES_DIR / "apt_trade_day2.xml").read_text(encoding="utf-8")

    day1_raw, _ = collector.parse_response(day1_xml, lawd_cd="27260", deal_ymd="202612")
    day2_raw, _ = collector.parse_response(day2_xml, lawd_cd="27260", deal_ymd="202612")

    # 1일차 6건 중 중복 1건이 병합되어 5건이어야 하며, 등기일자가 병합되어야 한다.
    deduped_day1 = deduplicate_raw_trades(day1_raw)
    assert len(deduped_day1) == 5

    merged_dup = next(t for t in deduped_day1.values() if t.deal_amount == 110000)
    assert merged_dup.registration_date == "2026-12-24"
    assert merged_dup.apt_dong == "103동"

    # 수성롯데캐슬더퍼스트 거래는 1일차(미해제)와 2일차(해제)가 동일한 trade_id를 가져야 한다.
    lotte_day1 = next(t for t in day1_raw if t.apt_nm == "수성롯데캐슬더퍼스트")
    lotte_day2 = next(t for t in day2_raw if t.apt_nm == "수성롯데캐슬더퍼스트")
    assert lotte_day1.is_canceled is False
    assert lotte_day2.is_canceled is True
    assert generate_trade_id(lotte_day1) == generate_trade_id(lotte_day2)


def test_diff_detects_new_canceled_and_unchanged() -> None:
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

    # Day 1: 모두 신규 감지
    snap_day1 = apply_diff({}, day1_raw, run_date="2026-12-26")
    assert len(snap_day1) == 5
    assert all(r.status == "new" for r in snap_day1.values())
    assert all(r.first_seen_at == "2026-12-26" for r in snap_day1.values())

    siji_day1 = next(r for r in snap_day1.values() if r.apt_nm == "시지효성백년가약")
    assert siji_day1.is_canceled is True
    assert siji_day1.canceled_detected_at == "2026-12-26"

    # Day 2: 신규 3건, 해제 전환 1건(수성롯데캐슬), 미변경 4건
    snap_day2 = apply_diff(snap_day1, day2_raw, run_date="2026-12-27")
    assert len(snap_day2) == 8

    statuses = {r.status for r in snap_day2.values()}
    assert statuses == {"new", "canceled", "unchanged"}

    new_records = [r for r in snap_day2.values() if r.status == "new"]
    canceled_records = [r for r in snap_day2.values() if r.status == "canceled"]
    unchanged_records = [r for r in snap_day2.values() if r.status == "unchanged"]

    assert len(new_records) == 3
    assert all(r.first_seen_at == "2026-12-27" for r in new_records)

    assert len(canceled_records) == 1
    assert canceled_records[0].apt_nm == "수성롯데캐슬더퍼스트"
    assert canceled_records[0].first_seen_at == "2026-12-26"
    assert canceled_records[0].canceled_detected_at == "2026-12-27"
    assert canceled_records[0].cancel_deal_day == "2026-12-26"

    # 이미 1일차에 해제됐던 시지효성백년가약은 unchanged 유지 및 최초 해제감지일 보존
    siji_day2 = next(r for r in unchanged_records if r.apt_nm == "시지효성백년가약")
    assert siji_day2.canceled_detected_at == "2026-12-26"
    assert len(unchanged_records) == 4


def test_api_failure_preserves_existing_trades_json_and_exits_1(tmp_path: Path) -> None:
    trades_path = tmp_path / "data" / "trades.json"
    summary_path = tmp_path / "data" / "latest_summary.json"
    logs_dir = tmp_path / "logs"

    day1_xml = (FIXTURES_DIR / "apt_trade_day1.xml").read_text(encoding="utf-8")

    # 1차 정상 실행으로 trades.json 생성
    code_ok = run_pipeline(
        base_date=date(2026, 12, 26),
        trades_path=trades_path,
        summary_path=summary_path,
        logs_dir=logs_dir,
        collector=StubCollector({"202612": day1_xml}),
    )
    assert code_ok == 0
    assert trades_path.exists()
    before_bytes = trades_path.read_bytes()

    # 2차 실행 시 API 오류 발생 → exit code 1, 기존 trades.json 내용 1바이트도 변경되지 않아야 함
    code_fail = run_pipeline(
        base_date=date(2026, 12, 27),
        trades_path=trades_path,
        summary_path=summary_path,
        logs_dir=logs_dir,
        collector=StubCollector(CollectorError("API 트래픽 초과")),
    )
    assert code_fail == 1
    assert trades_path.read_bytes() == before_bytes

    snapshot = load_snapshot(trades_path)
    assert snapshot is not None
    assert len(snapshot.trades) == 5


def test_partial_month_failure_does_not_overwrite_trades_json(tmp_path: Path) -> None:
    trades_path = tmp_path / "data" / "trades.json"
    summary_path = tmp_path / "data" / "latest_summary.json"
    logs_dir = tmp_path / "logs"

    day1_xml = (FIXTURES_DIR / "apt_trade_day1.xml").read_text(encoding="utf-8")

    # 1차 정상 실행
    assert (
        run_pipeline(
            base_date=date(2026, 12, 26),
            trades_path=trades_path,
            summary_path=summary_path,
            logs_dir=logs_dir,
            collector=StubCollector({"202612": day1_xml}),
        )
        == 0
    )
    before_bytes = trades_path.read_bytes()

    class PartialFailCollector(AptTradeCollector):
        def fetch_month(self, lawd_cd: str, deal_ymd: str):
            if deal_ymd == "202611":
                trades, _ = self.parse_response(day1_xml, lawd_cd=lawd_cd, deal_ymd=deal_ymd)
                return trades
            raise CollectorError("202612 조회 중 서버 점검")

    # 11월은 성공하고 12월에서 실패해도 기존 스냅샷은 그대로 보존되어야 한다.
    exit_code = run_pipeline(
        base_date=date(2026, 12, 27),
        trades_path=trades_path,
        summary_path=summary_path,
        logs_dir=logs_dir,
        collector=PartialFailCollector(api_key="test_key"),
    )
    assert exit_code == 1
    assert trades_path.read_bytes() == before_bytes

