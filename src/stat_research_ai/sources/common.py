"""학술 검색 출처가 함께 사용하는 요청·결과 자료형."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol


@dataclass(frozen=True)
class SearchRequest:
    """한 출처·검색어 조합의 검색 요청."""

    keyword: str
    date_from: date
    date_to: date
    limit: int


@dataclass
class SourceBatch:
    """검색 출처 하나가 반환한 논문과 실제 호출 정보를 담습니다."""

    source: str
    papers: list[dict[str, Any]] = field(default_factory=list)
    total_count: int | None = None
    api_calls: int = 0
    retries: int = 0


class SourceAdapter(Protocol):
    """모든 검색 출처가 구현하는 최소 인터페이스."""

    name: str

    def search(self, request: SearchRequest) -> SourceBatch:
        """요청된 검색어로 출처를 조회하고 공통 논문 딕셔너리를 반환합니다."""

