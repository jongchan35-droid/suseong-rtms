from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from src.collectors.base import BaseCollector, CollectorError
from src.models import RawTrade

SUCCESS_RESULT_CODES = {"00", "000", "0000"}


def _get_text(item: ET.Element, *tag_names: str) -> str:
    """여러 후보 태그명(영문 v2 우선, 한글 v1 폴백) 중 첫 번째 텍스트 값을 반환한다."""
    for tag in tag_names:
        elem = item.find(tag)
        if elem is not None and elem.text is not None:
            return elem.text.strip()
    return ""


def _parse_int(value: str, field_name: str) -> int:
    cleaned = value.replace(",", "").strip()
    if not cleaned:
        raise CollectorError(f"필수 정수 필드가 비어 있습니다: {field_name}")
    try:
        return int(cleaned)
    except ValueError as exc:
        raise CollectorError(f"정수 파싱 실패 ({field_name}={value!r})") from exc


def _parse_optional_int(value: str) -> int | None:
    cleaned = value.replace(",", "").strip()
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None


def _parse_float(value: str, field_name: str) -> float:
    cleaned = value.replace(",", "").strip()
    if not cleaned:
        raise CollectorError(f"필수 실수 필드가 비어 있습니다: {field_name}")
    try:
        return float(cleaned)
    except ValueError as exc:
        raise CollectorError(f"실수 파싱 실패 ({field_name}={value!r})") from exc


def _normalize_optional_date(raw: str) -> str | None:
    """'26.12.20', '2026.12.20', '2026-12-20', '20261220' 등을 YYYY-MM-DD로 정규화한다."""
    cleaned = raw.strip()
    if not cleaned or cleaned in {"-", "N/A"}:
        return None

    match_short = re.fullmatch(r"(\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", cleaned)
    if match_short:
        yy, mm, dd = match_short.groups()
        return f"20{yy}-{int(mm):02d}-{int(dd):02d}"

    match_full = re.fullmatch(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})", cleaned)
    if match_full:
        yyyy, mm, dd = match_full.groups()
        return f"{yyyy}-{int(mm):02d}-{int(dd):02d}"

    match_compact = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", cleaned)
    if match_compact:
        yyyy, mm, dd = match_compact.groups()
        return f"{yyyy}-{mm}-{dd}"

    return cleaned


def _normalize_dealing_type(raw: str) -> tuple[str, bool]:
    """거래유형 문자열을 정규화하고 직거래 여부를 반환한다."""
    cleaned = raw.strip()
    if not cleaned:
        return "미상", False
    if "직거래" in cleaned:
        return "직거래", True
    if "중개" in cleaned:
        return "중개거래", False
    return cleaned, False


class AptTradeCollector(BaseCollector):
    """국토교통부 아파트 매매 실거래가 상세 자료(RTMSDataSvcAptTradeDev) 수집기."""

    property_type = "apt_trade"
    source_name = "RTMSDataSvcAptTradeDev"
    endpoint_url = (
        "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
    )

    def parse_response(
        self,
        xml_text: str,
        lawd_cd: str,
        deal_ymd: str,
    ) -> tuple[list[RawTrade], int]:
        if not xml_text or not xml_text.strip():
            raise CollectorError("API 응답 본문이 비어 있습니다.")

        root = ET.fromstring(xml_text)

        # 공공데이터포털 게이트웨이 레벨 오류 처리 (트래픽 초과, 서비스 점검, 키 오류 등)
        if root.tag == "OpenAPI_ServiceResponse":
            reason_code = _get_text(root, "cmmMsgHeader/returnReasonCode") or "UNKNOWN"
            err_msg = (
                _get_text(root, "cmmMsgHeader/returnAuthMsg")
                or _get_text(root, "cmmMsgHeader/errMsg")
                or "OpenAPI 게이트웨이 오류"
            )
            raise CollectorError(f"OpenAPI 게이트웨이 오류 (code={reason_code}): {err_msg}")

        header = root.find("header")
        if header is None:
            raise CollectorError("XML 응답에 <header> 요소가 없습니다.")

        result_code = _get_text(header, "resultCode")
        result_msg = _get_text(header, "resultMsg")
        if result_code not in SUCCESS_RESULT_CODES:
            raise CollectorError(
                f"API 오류 응답 (resultCode={result_code}, resultMsg={result_msg})"
            )

        body = root.find("body")
        if body is None:
            return [], 0

        total_count_text = _get_text(body, "totalCount")
        total_count = int(total_count_text) if total_count_text.isdigit() else 0

        items_container = body.find("items")
        if items_container is None:
            return [], total_count

        trades: list[RawTrade] = []
        for item in items_container.findall("item"):
            trades.append(self._parse_item(item, lawd_cd=lawd_cd, deal_ymd=deal_ymd))

        return trades, total_count

    def _parse_item(self, item: ET.Element, *, lawd_cd: str, deal_ymd: str) -> RawTrade:
        year = _parse_int(_get_text(item, "dealYear", "년"), "dealYear")
        month = _parse_int(_get_text(item, "dealMonth", "월"), "dealMonth")
        day = _parse_int(_get_text(item, "dealDay", "일"), "dealDay")
        deal_date = f"{year:04d}-{month:02d}-{day:02d}"

        umd_nm = _get_text(item, "umdNm", "법정동")
        apt_nm = _get_text(item, "aptNm", "아파트")
        jibun = _get_text(item, "jibun", "지번")
        exclu_use_ar = _parse_float(_get_text(item, "excluUseAr", "전용면적"), "excluUseAr")
        floor = _parse_int(_get_text(item, "floor", "층"), "floor")
        deal_amount = _parse_int(_get_text(item, "dealAmount", "거래금액"), "dealAmount")
        build_year = _parse_optional_int(_get_text(item, "buildYear", "건축년도"))

        dealing_type, is_direct_deal = _normalize_dealing_type(
            _get_text(item, "dealingGbn", "거래유형")
        )

        cdeal_type = _get_text(item, "cdealType", "해제여부")
        cancel_deal_day = _normalize_optional_date(
            _get_text(item, "cdealDay", "해제사유발생일")
        )
        is_canceled = bool(cdeal_type and cdeal_type.upper() not in {"N", "FALSE", "0"}) or (
            cancel_deal_day is not None
        )

        registration_date = _normalize_optional_date(_get_text(item, "rgstDate", "등기일자"))
        apt_dong = _get_text(item, "aptDong", "동") or None

        return RawTrade(
            property_type=self.property_type,
            lawd_cd=lawd_cd,
            deal_ymd=f"{year:04d}{month:02d}" if not deal_ymd else deal_ymd,
            deal_date=deal_date,
            umd_nm=umd_nm,
            apt_nm=apt_nm,
            jibun=jibun,
            build_year=build_year,
            exclu_use_ar=exclu_use_ar,
            floor=floor,
            deal_amount=deal_amount,
            dealing_type=dealing_type,
            is_direct_deal=is_direct_deal,
            is_canceled=is_canceled,
            cancel_deal_day=cancel_deal_day,
            registration_date=registration_date,
            apt_dong=apt_dong,
        )
