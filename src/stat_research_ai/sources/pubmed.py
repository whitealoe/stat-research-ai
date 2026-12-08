"""NCBI PubMed E-utilities 기반 논문 검색 어댑터."""

from __future__ import annotations

import os
import time
import xml.etree.ElementTree as ET
from typing import Any

import requests

from stat_research_ai.sources.common import SearchRequest, SourceBatch


BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


class PubMedError(RuntimeError):
    """PubMed E-utilities 요청 또는 응답 오류."""


def _text(node: ET.Element | None) -> str:
    if node is None:
        return ""
    return " ".join(part.strip() for part in node.itertext() if part.strip())


def _pubmed_query(keyword: str, date_from: str, date_to: str) -> str:
    """검색어를 제목·초록 필드로 제한하고 출판일 구간을 추가합니다."""
    phrase = keyword.replace('"', " ").strip()
    return f'("{phrase}"[Title/Abstract]) AND ({date_from}:{date_to}[Date - Publication])'


def _parse_article(article: ET.Element, keyword: str) -> dict[str, Any]:
    medline = article.find("MedlineCitation")
    record = medline.find("Article") if medline is not None else None
    if record is None:
        raise PubMedError("PubMed 응답에 Article 요소가 없습니다.")
    pmid = _text(medline.find("PMID") if medline is not None else None)
    title = _text(record.find("ArticleTitle"))
    abstract_node = record.find("Abstract")
    abstract = " ".join(_text(node) for node in (abstract_node.findall("AbstractText") if abstract_node is not None else []) if _text(node))
    authors = []
    for author in record.findall("./AuthorList/Author"):
        name = " ".join(filter(None, (_text(author.find("ForeName")), _text(author.find("LastName")))))
        name = name or _text(author.find("CollectiveName"))
        if name:
            authors.append(name)
    journal = _text(record.find("./Journal/Title"))
    pub_date = record.find("./Journal/JournalIssue/PubDate")
    date_value = ""
    if pub_date is not None:
        year = _text(pub_date.find("Year")) or _text(pub_date.find("MedlineDate"))[:4]
        month = _text(pub_date.find("Month"))
        day = _text(pub_date.find("Day"))
        date_value = year
        if month.isdigit():
            date_value += f"-{int(month):02d}"
            if day.isdigit():
                date_value += f"-{int(day):02d}"
    ids = article.find("PubmedData/ArticleIdList")
    doi = ""
    if ids is not None:
        doi = next((_text(item) for item in ids.findall("ArticleId") if item.attrib.get("IdType", "").casefold() == "doi"), "")
    types = [_text(node) for node in record.findall("./PublicationTypeList/PublicationType") if _text(node)]
    mesh_terms = [_text(node) for node in (medline.findall("./MeshHeadingList/MeshHeading/DescriptorName") if medline is not None else []) if _text(node)]
    return {
        "source": "pubmed", "pmid": pmid, "doi": doi, "title": title,
        "authors": "; ".join(authors), "publication_date": date_value,
        "publication_year": date_value[:4], "journal": journal,
        "abstract": abstract, "paper_type": "; ".join(types),
        "landing_page_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "",
        "matched_keywords": [keyword], "mesh_terms": mesh_terms,
        "source_payload_xml": ET.tostring(article, encoding="unicode"),
    }


class PubMedAdapter:
    """Rate-limited client for the NCBI ESearch and EFetch endpoints."""

    name = "pubmed"

    def __init__(self, timeout_seconds: float = 30, max_retries: int = 3,
                 session: requests.Session | None = None, api_key: str | None = None,
                 email: str | None = None, tool: str = "stat-research-ai") -> None:
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self.api_key = api_key or os.getenv("NCBI_API_KEY")
        self.email = email or os.getenv("NCBI_EMAIL")
        self.tool = tool
        self._last_request = 0.0
        self.api_calls = 0
        self.retries = 0

    def _get_xml(self, endpoint: str, params: dict[str, Any]) -> ET.Element:
        params = dict(params, tool=self.tool)
        if self.api_key:
            params["api_key"] = self.api_key
        if self.email:
            params["email"] = self.email
        min_interval = 0.11 if self.api_key else 0.34
        for attempt in range(self.max_retries + 1):
            pause = min_interval - (time.monotonic() - self._last_request)
            if pause > 0:
                time.sleep(pause)
            try:
                response = self.session.get(f"{BASE_URL}/{endpoint}.fcgi", params=params, timeout=self.timeout_seconds)
                self._last_request = time.monotonic()
                self.api_calls += 1
                if response.status_code == 429 or 500 <= response.status_code < 600:
                    if attempt < self.max_retries:
                        self.retries += 1
                        time.sleep(min(float(response.headers.get("Retry-After", 1)), 10))
                        continue
                response.raise_for_status()
                try:
                    root = ET.fromstring(response.content)
                except ET.ParseError as exc:
                    raise PubMedError(f"PubMed XML 응답을 해석하지 못했습니다: {exc}") from exc
                if root.find("ERROR") is not None:
                    raise PubMedError(_text(root.find("ERROR")))
                return root
            except requests.RequestException as exc:
                if attempt < self.max_retries:
                    self.retries += 1
                    time.sleep(min(2**attempt, 10))
                    continue
                raise PubMedError(f"PubMed 요청 실패: {exc}") from exc
        raise PubMedError("PubMed 요청 재시도 한도를 초과했습니다.")

    def search(self, request: SearchRequest) -> SourceBatch:
        before_calls, before_retries = self.api_calls, self.retries
        term = _pubmed_query(request.keyword, request.date_from.strftime("%Y/%m/%d"), request.date_to.strftime("%Y/%m/%d"))
        search = self._get_xml("esearch", {"db": "pubmed", "term": term, "retmode": "xml", "retstart": 0, "retmax": min(request.limit, 10000)})
        count = int(_text(search.find("Count")) or 0)
        ids = [_text(node) for node in search.findall("IdList/Id")]
        papers: list[dict[str, Any]] = []
        if ids:
            fetched = self._get_xml("efetch", {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"})
            for article in fetched.findall(".//PubmedArticle"):
                try:
                    papers.append(_parse_article(article, request.keyword))
                except PubMedError:
                    continue
        return SourceBatch(self.name, papers, count, self.api_calls-before_calls, self.retries-before_retries)

