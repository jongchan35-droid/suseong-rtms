from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from typing import Callable
from urllib.parse import unquote

import requests

from src.models import RawTrade

logger = logging.getLogger(__name__)
_SERVICE_KEY_RE = re.compile(r"(serviceKey=)[^&\s\"']+", re.IGNORECASE)


def mask_sensitive_text(text: str) -> str:
    """에러 메시지·URL 로그에 포함된 serviceKey 쿼리 값을 마스킹한다."""
    return _SERVICE_KEY_RE.sub(r"\1***", text)


class CollectorError(RuntimeError):
    """공공데이터 API 수집·응답·파싱 실패 시 발생하는 예외."""


def normalize_service_key(raw_key: str) -> str:
    """requests params 전달 시 이중 인코딩을 방지하도록 인증키를 정규화한다.

    - Decoding 키(일반적인 Base64 문자 +, /, =)는 그대로 반환되어 requests가 정확히 1회 인코딩한다.
    - 이미 퍼센트 인코딩된 Encoding 키(%2B, %2F, %3D 등)가 들어온 경우 1회 디코딩해
      이중 인코딩(%252B 등)을 방지한다.
    """
    key = raw_key.strip()
    if not key:
        raise ValueError("인증키가 비어 있습니다.")

    # 이미 인코딩된 키라면 unquote하여 raw decoding 키 형태로 복원
    if "%" in key:
        unquoted = unquote(key)
        if unquoted != key:
            return unquoted
    return key


class BaseCollector(ABC):
    """부동산 실거래가 Open API 수집기 추상 베이스 클래스.

    추후 전월세/오피스텔/연립다세대 API 수집기는 이 클래스를 상속해
    endpoint_url, property_type, source_name, parse_response만 구현한다.
    """

    property_type: str = ""
    source_name: str = ""
    endpoint_url: str = ""

    def __init__(
        self,
        api_key: str,
        *,
        session: requests.Session | None = None,
        max_retries: int = 3,
        backoff_base: float = 5.0,
        timeout: float = 25.0,
        num_of_rows: int = 1000,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.service_key = normalize_service_key(api_key)
        self.session = session or requests.Session()
        if session is None:
            self.session.headers.setdefault(
                "User-Agent",
                "Mozilla/5.0 (compatible; suseong-rtms/1.0)",
            )
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.timeout = timeout
        self.num_of_rows = num_of_rows
        self.sleep_fn = sleep_fn

    def build_params(self, lawd_cd: str, deal_ymd: str, page_no: int) -> dict[str, str | int]:
        """API 요청 쿼리 파라미터를 생성한다."""
        return {
            "serviceKey": self.service_key,
            "LAWD_CD": lawd_cd,
            "DEAL_YMD": deal_ymd,
            "pageNo": page_no,
            "numOfRows": self.num_of_rows,
        }

    def fetch_month(self, lawd_cd: str, deal_ymd: str) -> list[RawTrade]:
        """지정한 지역코드(LAWD_CD)와 계약년월(YYYYMM)의 전체 페이지 거래를 수집한다."""
        all_trades: list[RawTrade] = []
        page_no = 1

        while True:
            trades, total_count = self._fetch_page_with_retry(
                lawd_cd=lawd_cd,
                deal_ymd=deal_ymd,
                page_no=page_no,
            )
            all_trades.extend(trades)

            if total_count <= 0 or not trades:
                break
            if page_no * self.num_of_rows >= total_count:
                break
            page_no += 1

        logger.info(
            "수집 완료: source=%s lawd_cd=%s deal_ymd=%s count=%d",
            self.source_name,
            lawd_cd,
            deal_ymd,
            len(all_trades),
        )
        return all_trades

    def _fetch_page_with_retry(
        self,
        *,
        lawd_cd: str,
        deal_ymd: str,
        page_no: int,
    ) -> tuple[list[RawTrade], int]:
        """단일 페이지를 지수 백오프로 최대 max_retries회 재시도하며 조회·파싱한다."""
        last_error: Exception | None = None
        total_attempts = self.max_retries + 1

        for attempt in range(total_attempts):
            try:
                params = self.build_params(lawd_cd=lawd_cd, deal_ymd=deal_ymd, page_no=page_no)
                response = self.session.get(
                    self.endpoint_url,
                    params=params,
                    timeout=self.timeout,
                )
                if response.status_code != 200:
                    raise CollectorError(
                        f"HTTP 오류 응답: status={response.status_code} "
                        f"lawd_cd={lawd_cd} deal_ymd={deal_ymd} page={page_no}"
                    )

                response.encoding = response.encoding or "utf-8"
                return self.parse_response(
                    xml_text=response.text,
                    lawd_cd=lawd_cd,
                    deal_ymd=deal_ymd,
                )
            except (requests.RequestException, ET.ParseError, CollectorError) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    delay = self.backoff_base * (2**attempt)
                    logger.warning(
                        "API 요청/파싱 실패 (재시도 %d/%d, %.1f초 대기): "
                        "lawd_cd=%s deal_ymd=%s page=%d error=%s",
                        attempt + 1,
                        self.max_retries,
                        delay,
                        lawd_cd,
                        deal_ymd,
                        page_no,
                        type(exc).__name__,
                    )
                    self.sleep_fn(delay)
                else:
                    safe_err = mask_sensitive_text(str(exc))
                    logger.error(
                        "API 요청/파싱 최종 실패 (%d회 시도): "
                        "lawd_cd=%s deal_ymd=%s page=%d error=%s",
                        total_attempts,
                        lawd_cd,
                        deal_ymd,
                        page_no,
                        safe_err,
                    )

        safe_last = mask_sensitive_text(str(last_error))
        raise CollectorError(
            f"{self.source_name} 조회 실패 (lawd_cd={lawd_cd}, deal_ymd={deal_ymd}, page={page_no}): "
            f"{safe_last}"
        ) from last_error

    @abstractmethod
    def parse_response(
        self,
        xml_text: str,
        lawd_cd: str,
        deal_ymd: str,
    ) -> tuple[list[RawTrade], int]:
        """XML 응답 본문을 파싱해 (거래 목록, 전체 건수)를 반환한다."""
