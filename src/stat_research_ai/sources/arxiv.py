"""arXiv 공식 Atom API 검색 어댑터."""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from typing import Any

import requests

from stat_research_ai.sources.common import SearchRequest, SourceBatch


ARXIV_API_URL = "https://export.arxiv.org/api/query"
ATOM = "http://www.w3.org/2005/Atom"
ARXIV = "http://arxiv.org/schemas/atom"
OPENSEARCH = "http://a9.com/-/spec/opensearch/1.1/"


class ArxivError(RuntimeError):
    """arXiv API 요청 또는 Atom 응답 오류."""


def normalize_arxiv_id(value: str) -> str:
    """arXiv abs/pdf URL의 버전 접미사를 제거해 ID를 통일합니다."""
    match = re.search(r"(?:abs/|pdf/)?((?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7}))(?:v\d+)?", value, re.I)
    return match.group(1).casefold() if match else value.strip().casefold()


def _entry_record(entry: ET.Element, keyword: str) -> dict[str, Any]:
    title = " ".join((entry.findtext(f"{{{ATOM}}}title") or "").split())
    abstract = " ".join((entry.findtext(f"{{{ATOM}}}summary") or "").split())
    url = entry.findtext(f"{{{ATOM}}}id") or ""
    arxiv_id = normalize_arxiv_id(url)
    authors = [a.findtext(f"{{{ATOM}}}name", "").strip() for a in entry.findall(f"{{{ATOM}}}author")]
    published = entry.findtext(f"{{{ATOM}}}published", "")
    journal_ref = entry.findtext(f"{{{ARXIV}}}journal_ref", "")
    published_doi = entry.findtext(f"{{{ARXIV}}}doi", "").strip()
    categories = [node.attrib.get("term", "") for node in entry.findall(f"{{{ATOM}}}category") if node.attrib.get("term")]
    pdf_url = next((link.attrib.get("href", "") for link in entry.findall(f"{{{ATOM}}}link") if link.attrib.get("title") == "pdf"), "")
    return {
        "source": "arxiv", "arxiv_id": arxiv_id, "doi": "", "published_doi": published_doi,
        "title": title, "authors": "; ".join(name for name in authors if name),
        "publication_date": published[:10], "publication_year": published[:4],
        "abstract": abstract, "journal": journal_ref, "paper_type": "preprint",
        "landing_page_url": f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else url,
        "pdf_url": pdf_url, "arxiv_categories": categories,
        "matched_keywords": [keyword], "source_payload_xml": ET.tostring(entry, encoding="unicode"),
    }


class ArxivAdapter:
    """arXiv 검색·페이지 조회를 요청당 최대 2,000편으로 제한합니다."""

    name = "arxiv"

    def __init__(self, timeout_seconds: float = 30, max_retries: int = 3,
                 session: requests.Session | None = None, request_delay_seconds: float = 3.0) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self.request_delay_seconds = request_delay_seconds
        self._last_request = 0.0
        self.api_calls = 0
        self.retries = 0

    def _get_feed(self, params: dict[str, Any]) -> ET.Element:
        pause = self.request_delay_seconds - (time.monotonic() - self._last_request)
        if pause > 0:
            time.sleep(pause)
        for attempt in range(self.max_retries + 1):
            try:
                response = self.session.get(ARXIV_API_URL, params=params, timeout=self.timeout_seconds)
                self.api_calls += 1
                self._last_request = time.monotonic()
                response.raise_for_status()
                return ET.fromstring(response.content)
            except (requests.RequestException, ET.ParseError) as exc:
                if attempt < self.max_retries:
                    self.retries += 1
                    time.sleep(min(2**attempt, 10))
                    continue
                raise ArxivError(f"arXiv API 요청/응답 실패: {exc}") from exc
        raise ArxivError("arXiv API 재시도 한도를 초과했습니다.")

    def search(self, request: SearchRequest) -> SourceBatch:
        before_calls, before_retries = self.api_calls, self.retries
        phrase = request.keyword.replace('"', " ").strip()
        date_start = request.date_from.strftime("%Y%m%d") + "0000"
        date_end = request.date_to.strftime("%Y%m%d") + "2359"
        query = f'all:"{phrase}" AND submittedDate:[{date_start} TO {date_end}]'
        papers: list[dict[str, Any]] = []
        total: int | None = None
        start = 0
        while len(papers) < request.limit:
            count = min(2000, request.limit-len(papers))
            feed = self._get_feed({"search_query": query, "start": start, "max_results": count, "sortBy": "relevance", "sortOrder": "descending"})
            if total is None:
                total = int(feed.findtext(f"{{{OPENSEARCH}}}totalResults", "0"))
            entries = feed.findall(f"{{{ATOM}}}entry")
            papers.extend(_entry_record(entry, request.keyword) for entry in entries)
            if len(entries) < count:
                break
            start += len(entries)
        # arXiv의 공개 API는 출판일 범위 쿼리를 직접 제한하지 않아 응답 후 날짜를 거릅니다.
        filtered = [p for p in papers if not p["publication_date"] or request.date_from.isoformat() <= p["publication_date"] <= request.date_to.isoformat()]
        return SourceBatch(self.name, filtered[:request.limit], total, self.api_calls-before_calls, self.retries-before_retries)

