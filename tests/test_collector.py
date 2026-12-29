from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from src.collectors import AptTradeCollector, CollectorError, normalize_service_key

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _mock_response(text: str, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.encoding = "utf-8"
    return resp


def test_normalize_service_key_prevents_double_encoding() -> None:
    decoding_key = "abc+123/xyz=="
    encoding_key = "abc%2B123%2Fxyz%3D%3D"

    # Decoding 키는 그대로 유지되어 requests가 정확히 1회 인코딩한다.
    assert normalize_service_key(decoding_key) == decoding_key
    # 이미 인코딩된 Encoding 키가 들어와도 unquote되어 이중 인코딩(%252B)을 방지한다.
    assert normalize_service_key(encoding_key) == decoding_key

    req = requests.Request(
        "GET",
        AptTradeCollector.endpoint_url,
        params={"serviceKey": normalize_service_key(encoding_key)},
    ).prepare()
    assert req.url is not None
    assert "serviceKey=abc%2B123%2Fxyz%3D%3D" in req.url
    assert "%252B" not in req.url


def test_apt_trade_parse_day1_fixture() -> None:
    xml_text = (FIXTURES_DIR / "apt_trade_day1.xml").read_text(encoding="utf-8")
    collector = AptTradeCollector(api_key="dummy+key/123==")

    trades, total_count = collector.parse_response(xml_text, lawd_cd="27260", deal_ymd="202612")

    assert total_count == 6
    assert len(trades) == 6

    first = trades[0]
    assert first.deal_date == "2026-12-03"
    assert first.umd_nm == "범어동"
    assert first.apt_nm == "범어센트럴푸르지오"
    assert first.deal_amount == 100000
    assert first.dealing_type == "중개거래"
    assert first.is_direct_deal is False
    assert first.is_canceled is False
    assert first.registration_date == "2026-12-20"

    direct = trades[3]
    assert direct.dealing_type == "직거래"
    assert direct.is_direct_deal is True

    canceled = trades[5]
    assert canceled.is_canceled is True
    assert canceled.cancel_deal_day == "2026-12-18"


def test_retry_with_exponential_backoff_and_eventual_success() -> None:
    xml_ok = (FIXTURES_DIR / "apt_trade_day1.xml").read_text(encoding="utf-8")
    xml_err = (FIXTURES_DIR / "apt_trade_error.xml").read_text(encoding="utf-8")

    session = MagicMock(spec=requests.Session)
    session.get.side_effect = [
        requests.Timeout("timeout"),
        _mock_response(xml_err, status_code=200),
        _mock_response("<broken><xml", status_code=200),
        _mock_response(xml_ok, status_code=200),
    ]

    sleeps: list[float] = []
    collector = AptTradeCollector(
        api_key="dummy_key",
        session=session,
        max_retries=3,
        backoff_base=1.0,
        sleep_fn=sleeps.append,
    )

    trades = collector.fetch_month(lawd_cd="27260", deal_ymd="202612")

    assert len(trades) == 6
    assert session.get.call_count == 4
    assert sleeps == [1.0, 2.0, 4.0]


def test_retry_exhausted_raises_collector_error() -> None:
    xml_err = (FIXTURES_DIR / "apt_trade_error.xml").read_text(encoding="utf-8")

    session = MagicMock(spec=requests.Session)
    session.get.return_value = _mock_response(xml_err, status_code=200)

    sleeps: list[float] = []
    collector = AptTradeCollector(
        api_key="dummy_key",
        session=session,
        max_retries=3,
        backoff_base=0.5,
        sleep_fn=sleeps.append,
    )

    with pytest.raises(CollectorError, match="LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR"):
        collector.fetch_month(lawd_cd="27260", deal_ymd="202612")

    assert session.get.call_count == 4
    assert sleeps == [0.5, 1.0, 2.0]


def test_pagination_fetches_multiple_pages() -> None:
    page1 = """<?xml version="1.0" encoding="UTF-8"?>
    <response>
      <header><resultCode>000</resultCode><resultMsg>OK</resultMsg></header>
      <body>
        <items>
          <item>
            <aptNm>테스트단지</aptNm><umdNm>범어동</umdNm><jibun>1-1</jibun>
            <dealYear>2026</dealYear><dealMonth>12</dealMonth><dealDay>1</dealDay>
            <excluUseAr>84.0</excluUseAr><floor>5</floor><dealAmount>90,000</dealAmount>
            <dealingGbn>중개거래</dealingGbn>
          </item>
        </items>
        <numOfRows>1</numOfRows><pageNo>1</pageNo><totalCount>2</totalCount>
      </body>
    </response>
    """
    page2 = """<?xml version="1.0" encoding="UTF-8"?>
    <response>
      <header><resultCode>000</resultCode><resultMsg>OK</resultMsg></header>
      <body>
        <items>
          <item>
            <aptNm>테스트단지</aptNm><umdNm>범어동</umdNm><jibun>1-1</jibun>
            <dealYear>2026</dealYear><dealMonth>12</dealMonth><dealDay>2</dealDay>
            <excluUseAr>84.0</excluUseAr><floor>10</floor><dealAmount>95,000</dealAmount>
            <dealingGbn>중개거래</dealingGbn>
          </item>
        </items>
        <numOfRows>1</numOfRows><pageNo>2</pageNo><totalCount>2</totalCount>
      </body>
    </response>
    """
    session = MagicMock(spec=requests.Session)
    session.get.side_effect = [_mock_response(page1), _mock_response(page2)]

    collector = AptTradeCollector(api_key="dummy_key", session=session, num_of_rows=1)
    trades = collector.fetch_month(lawd_cd="27260", deal_ymd="202612")

    assert len(trades) == 2
    assert session.get.call_count == 2


def test_korean_legacy_tags_and_plugin_registry() -> None:
    from src.collectors import BaseCollector, create_collector, register_collector

    legacy_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <response>
      <header><resultCode>00</resultCode><resultMsg>NORMAL SERVICE.</resultMsg></header>
      <body>
        <items>
          <item>
            <거래금액>95,000</거래금액>
            <건축년도>2018</건축년도>
            <년>2026</년><월>12</월><일>8</일>
            <법정동>만촌동</법정동>
            <아파트>만촌삼정그린코아</아파트>
            <전용면적>84.91</전용면적>
            <지번>88-2</지번>
            <층>11</층>
            <거래유형>중개거래</거래유형>
            <해제여부>O</해제여부>
            <해제사유발생일>26.12.22</해제사유발생일>
            <등기일자>26.12.25</등기일자>
          </item>
        </items>
        <totalCount>1</totalCount>
      </body>
    </response>
    """
    collector = AptTradeCollector(api_key="dummy_key")
    trades, total = collector.parse_response(legacy_xml, lawd_cd="27260", deal_ymd="202612")
    assert total == 1
    assert trades[0].apt_nm == "만촌삼정그린코아"
    assert trades[0].is_canceled is True
    assert trades[0].cancel_deal_day == "2026-12-22"
    assert trades[0].registration_date == "2026-12-25"

    class DummyRentCollector(BaseCollector):
        property_type = "apt_rent_test"
        source_name = "RTMSDataSvcAptRent"
        endpoint_url = "https://example.com/rent"

        def parse_response(self, xml_text: str, lawd_cd: str, deal_ymd: str):
            return [], 0

    register_collector(DummyRentCollector)
    plugin = create_collector("apt_rent_test", api_key="dummy_key")
    assert isinstance(plugin, DummyRentCollector)


def test_error_message_masks_service_key() -> None:
    secret_key = "SUPER_SECRET_KEY_12345"
    session = MagicMock(spec=requests.Session)
    session.get.side_effect = requests.ConnectTimeout(
        f"Connection timed out for url: https://apis.data.go.kr/test?serviceKey={secret_key}&LAWD_CD=27260"
    )

    collector = AptTradeCollector(
        api_key=secret_key,
        session=session,
        max_retries=1,
        backoff_base=0.0,
        sleep_fn=lambda _: None,
    )

    with pytest.raises(CollectorError) as exc_info:
        collector.fetch_month(lawd_cd="27260", deal_ymd="202612")

    assert secret_key not in str(exc_info.value)
    assert "serviceKey=***" in str(exc_info.value)


