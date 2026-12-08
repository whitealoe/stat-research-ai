"""OpenAlex 논문 검색 및 CSV 저장 모듈.

OpenAlex Works 검색 API를 사용하며, API 키가 있으면 OPENALEX_API_KEY 환경변수에서
읽습니다. 검색 API 응답을 공통 CSV 열로 정리하고 DOI·정규화 제목으로 중복을 제거합니다.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
import tempfile
import time
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterable

import requests
import yaml

from stat_research_ai.sources.common import SearchRequest, SourceBatch


OPENALEX_WORKS_URL = "https://api.openalex.org/works"
PER_PAGE = 100  # OpenAlex 문서상 지원되는 페이지 크기 상한
MAX_OFFSET = 10_000  # 기본 페이지네이션 접근 한도
SELECT_FIELDS = ",".join(
    (
        "id",
        "doi",
        "title",
        "display_name",
        "publication_date",
        "publication_year",
        "type",
        "authorships",
        "primary_location",
        "best_oa_location",
        "open_access",
        "abstract_inverted_index",
        "cited_by_count",
    )
)
CSV_COLUMNS = (
    "openalex_id",
    "doi",
    "title",
    "authors",
    "publication_date",
    "publication_year",
    "journal",
    "type",
    "is_open_access",
    "landing_page_url",
    "pdf_url",
    "cited_by_count",
    "abstract",
    "matched_keywords",
)


class OpenAlexError(RuntimeError):
    """검색 설정 또는 OpenAlex 요청·응답 오류를 나타냅니다."""


@dataclass(frozen=True)
class SearchConfig:
    """검증된 검색 설정."""

    keywords: tuple[str, ...]
    date_from: date
    date_to: date
    max_results: int
    timeout_seconds: float
    max_retries: int
    output_csv: Path
    database_path: Path = Path("data/papers.db")


def load_config(path: str | Path) -> SearchConfig:
    """YAML 설정을 읽고 검색에 필요한 값과 날짜 범위를 검증합니다."""

    config_path = Path(path)
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise OpenAlexError(f"설정 파일을 읽을 수 없습니다: {config_path} ({exc})") from exc
    except yaml.YAMLError as exc:
        raise OpenAlexError(f"YAML 설정 형식이 올바르지 않습니다: {exc}") from exc

    section = raw.get("openalex") if isinstance(raw, dict) else None
    if not isinstance(section, dict):
        raise OpenAlexError("설정 파일에 'openalex' 항목이 필요합니다.")

    keywords = section.get("keywords")
    if not isinstance(keywords, list):
        raise OpenAlexError("openalex.keywords는 한 개 이상의 문자열 목록이어야 합니다.")
    clean_keywords = tuple(dict.fromkeys(k.strip() for k in keywords if isinstance(k, str) and k.strip()))
    if not clean_keywords:
        raise OpenAlexError("openalex.keywords에 빈 문자열이 아닌 검색어를 한 개 이상 입력하세요.")

    try:
        date_from = date.fromisoformat(str(section.get("date_from", "")))
        date_to = date.fromisoformat(str(section.get("date_to", "")))
    except ValueError as exc:
        raise OpenAlexError("date_from과 date_to는 YYYY-MM-DD 형식이어야 합니다.") from exc
    if date_from > date_to:
        raise OpenAlexError("date_from은 date_to보다 늦을 수 없습니다.")

    max_results = section.get("max_results")
    if isinstance(max_results, bool) or not isinstance(max_results, int) or not 1 <= max_results <= MAX_OFFSET:
        raise OpenAlexError(f"max_results는 1부터 {MAX_OFFSET} 사이의 정수여야 합니다.")

    timeout = section.get("timeout_seconds", 30)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise OpenAlexError("timeout_seconds는 0보다 큰 숫자여야 합니다.")
    retries = section.get("max_retries", 3)
    if isinstance(retries, bool) or not isinstance(retries, int) or not 0 <= retries <= 10:
        raise OpenAlexError("max_retries는 0부터 10 사이의 정수여야 합니다.")

    output_csv = Path(section.get("output_csv", "reports/openalex_results.csv"))
    if not output_csv.is_absolute():
        output_csv = Path.cwd() / output_csv

    database_section = raw.get("database", {}) if isinstance(raw, dict) else {}
    if not isinstance(database_section, dict):
        raise OpenAlexError("database 항목은 path 설정을 포함하는 객체여야 합니다.")
    legacy_summarizer = raw.get("summarizer", {}) if isinstance(raw, dict) else {}
    legacy_db_path = legacy_summarizer.get("database_path") if isinstance(legacy_summarizer, dict) else None
    database_path = Path(database_section.get("path") or legacy_db_path or "data/papers.db")
    if not database_path.is_absolute():
        database_path = Path.cwd() / database_path

    return SearchConfig(
        keywords=clean_keywords,
        date_from=date_from,
        date_to=date_to,
        max_results=max_results,
        timeout_seconds=float(timeout),
        max_retries=retries,
        output_csv=output_csv,
        database_path=database_path,
    )


def normalize_doi(value: Any) -> str:
    """DOI URL·접두어를 제거해 비교 가능한 소문자 DOI로 바꿉니다."""

    if value is None:
        return ""
    doi = str(value).strip().casefold()
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi)
    doi = re.sub(r"^doi:\s*", "", doi)
    return doi.strip()


def normalize_title(value: Any) -> str:
    """대소문자·구두점 차이를 줄인 제목 중복 비교 키를 만듭니다."""

    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).casefold()
    return " ".join(re.findall(r"[\w]+", text, flags=re.UNICODE))


def reconstruct_abstract(index: Any) -> str:
    """OpenAlex의 단어-위치 역색인으로 초록 문장을 복원합니다."""

    if not isinstance(index, dict):
        return ""
    positioned_words: list[tuple[int, str]] = []
    for word, positions in index.items():
        if isinstance(positions, list):
            positioned_words.extend(
                (position, str(word))
                for position in positions
                if isinstance(position, int) and not isinstance(position, bool)
            )
    positioned_words.sort(key=lambda item: item[0])
    return " ".join(word for _, word in positioned_words)


def deduplicate_works(works: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """DOI를 우선 사용하고, DOI가 없으면 정규화 제목으로 중복을 제거합니다."""

    unique: list[dict[str, Any]] = []
    doi_to_position: dict[str, int] = {}
    title_to_position: dict[str, int] = {}
    for work in works:
        doi = normalize_doi(work.get("doi"))
        title = normalize_title(work.get("title") or work.get("display_name"))
        position = doi_to_position.get(doi) if doi else None
        # DOI가 한쪽 레코드에만 있을 때는 같은 제목을 이용해 두 레코드를 연결합니다.
        # 서로 다른 DOI가 모두 있으면 제목이 같아도 별도 논문일 수 있어 병합하지 않습니다.
        if position is None and title in title_to_position:
            possible_position = title_to_position[title]
            existing_doi = normalize_doi(unique[possible_position].get("doi"))
            if not doi or not existing_doi:
                position = possible_position

        if position is not None:
            existing = unique[position]
            keywords = list(existing.get("matched_keywords", []))
            for keyword in work.get("matched_keywords", []):
                if keyword not in keywords:
                    keywords.append(keyword)
            existing["matched_keywords"] = keywords
            # 중복 레코드 중 메타데이터가 더 완전한 항목으로 빈 필드만 보완합니다.
            for field, value in work.items():
                if (existing.get(field) is None or existing.get(field) == "") and value not in (None, ""):
                    existing[field] = value
            if doi:
                doi_to_position.setdefault(doi, position)
            if title:
                title_to_position.setdefault(title, position)
            continue

        copied = dict(work)
        copied["matched_keywords"] = list(dict.fromkeys(copied.get("matched_keywords", [])))
        position = len(unique)
        if doi:
            doi_to_position.setdefault(doi, position)
        if title:
            title_to_position.setdefault(title, position)
        unique.append(copied)
    return unique


class OpenAlexClient:
    """OpenAlex Works API를 호출하고 재시도 가능한 오류를 처리합니다."""

    def __init__(
        self,
        timeout_seconds: float = 30,
        max_retries: int = 3,
        api_key: str | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.api_key = api_key or os.getenv("OPENALEX_API_KEY")
        self.session = session or requests.Session()
        self.api_calls = 0
        self.retries = 0

    def _get_json(self, params: dict[str, Any]) -> dict[str, Any]:
        """일시적인 네트워크·429·5xx 오류를 제한 횟수만큼 재시도합니다."""

        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        for attempt in range(self.max_retries + 1):
            if attempt:
                self.retries += 1
            try:
                self.api_calls += 1
                response = self.session.get(
                    OPENALEX_WORKS_URL,
                    params=params,
                    headers=headers,
                    timeout=self.timeout_seconds,
                )
            except requests.RequestException as exc:
                if attempt < self.max_retries:
                    time.sleep(min(2**attempt, 30))
                    continue
                raise OpenAlexError(f"OpenAlex 네트워크 요청에 실패했습니다: {exc}") from exc

            if response.status_code == 429 or 500 <= response.status_code < 600:
                if attempt < self.max_retries:
                    retry_after = response.headers.get("Retry-After", "")
                    try:
                        delay = min(max(float(retry_after), 0), 30) if retry_after else min(2**attempt, 30)
                    except ValueError:
                        delay = min(2**attempt, 30)
                    time.sleep(delay)
                    continue
                excerpt = response.text[:300]
                raise OpenAlexError(
                    f"OpenAlex API가 재시도 후에도 HTTP {response.status_code}를 반환했습니다: {excerpt}"
                )

            if not 200 <= response.status_code < 300:
                excerpt = response.text[:300]
                raise OpenAlexError(f"OpenAlex API 오류 HTTP {response.status_code}: {excerpt}")

            try:
                payload = response.json()
            except (ValueError, requests.JSONDecodeError) as exc:
                raise OpenAlexError("OpenAlex 응답을 JSON으로 읽을 수 없습니다.") from exc
            if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
                raise OpenAlexError("OpenAlex 응답에 results 목록이 없습니다.")
            meta = payload.get("meta")
            if isinstance(meta, dict) and meta.get("timed_out") is True:
                if attempt < self.max_retries:
                    time.sleep(min(2**attempt, 30))
                    continue
                raise OpenAlexError("OpenAlex 검색이 시간 제한에 걸려 결과가 불완전합니다.")
            return payload

        raise OpenAlexError("OpenAlex 요청이 예상하지 못한 상태로 종료됐습니다.")

    def fetch_keyword(
        self,
        keyword: str,
        date_from: date,
        date_to: date,
        limit: int,
    ) -> list[dict[str, Any]]:
        """키워드와 출판일 구간으로 최대 limit건을 검색합니다."""

        works: list[dict[str, Any]] = []
        page = 1
        while len(works) < limit:
            per_page = min(PER_PAGE, limit - len(works))
            params: dict[str, Any] = {
                "search.title_abstract_keywords": keyword,
                "filter": (
                    f"from_publication_date:{date_from.isoformat()},"
                    f"to_publication_date:{date_to.isoformat()},type:article|preprint"
                ),
                "per_page": per_page,
                "page": page,
                "select": SELECT_FIELDS,
            }
            payload = self._get_json(params)
            batch = payload["results"]
            works.extend(item for item in batch if isinstance(item, dict))
            if len(batch) < per_page or not batch:
                break
            page += 1
        for work in works:
            work["matched_keywords"] = [keyword]
        return works[:limit]


class OpenAlexAdapter:
    """기존 OpenAlexClient를 공통 학술 검색 인터페이스에 연결합니다."""

    name = "openalex"

    def __init__(self, client: OpenAlexClient | None = None, timeout_seconds: float = 30,
                 max_retries: int = 3) -> None:
        self.client = client or OpenAlexClient(timeout_seconds, max_retries)
        self.api_calls = 0
        self.retries = 0

    def search(self, request: SearchRequest) -> SourceBatch:
        before_calls, before_retries = getattr(self.client, "api_calls", 0), getattr(self.client, "retries", 0)
        try:
            papers = self.client.fetch_keyword(request.keyword, request.date_from, request.date_to, request.limit)
        finally:
            self.api_calls += getattr(self.client, "api_calls", 0)-before_calls
            self.retries += getattr(self.client, "retries", 0)-before_retries
        for paper in papers:
            paper.setdefault("source", self.name)
        return SourceBatch(self.name, papers, len(papers), getattr(self.client, "api_calls", 0)-before_calls,
                           getattr(self.client, "retries", 0)-before_retries)


def _interleave_keyword_results(
    results_by_keyword: list[tuple[str, list[dict[str, Any]]]],
) -> list[dict[str, Any]]:
    """각 검색어의 관련도 순서를 유지하며 결과를 번갈아 합칩니다."""

    interleaved: list[dict[str, Any]] = []
    max_length = max((len(items) for _, items in results_by_keyword), default=0)
    for rank in range(max_length):
        for keyword, items in results_by_keyword:
            if rank < len(items):
                item = dict(items[rank])
                item["matched_keywords"] = [keyword]
                interleaved.append(item)
    return interleaved


def search_papers(config: SearchConfig, client: OpenAlexClient | None = None) -> list[dict[str, Any]]:
    """모든 설정 키워드를 조회하고 중복 제거 후 최대 결과 수를 반환합니다."""

    api = client or OpenAlexClient(config.timeout_seconds, config.max_retries)
    per_keyword: list[tuple[str, list[dict[str, Any]]]] = []
    for keyword in config.keywords:
        try:
            per_keyword.append(
                (
                    keyword,
                    api.fetch_keyword(keyword, config.date_from, config.date_to, config.max_results),
                )
            )
        except OpenAlexError as exc:
            raise OpenAlexError(f"키워드 '{keyword}' 검색이 실패했습니다. CSV는 저장하지 않았습니다. {exc}") from exc

    unique = deduplicate_works(_interleave_keyword_results(per_keyword))
    return unique[: config.max_results]


def _author_names(work: dict[str, Any]) -> str:
    """저자 목록에서 이름만 순서대로 추출합니다."""

    names = []
    for authorship in work.get("authorships") or []:
        author = authorship.get("author") if isinstance(authorship, dict) else None
        if isinstance(author, dict) and author.get("display_name"):
            names.append(str(author["display_name"]))
    return "; ".join(names)


def to_csv_row(work: dict[str, Any]) -> dict[str, Any]:
    """OpenAlex Works 레코드를 CSV의 고정 열로 변환합니다."""

    primary_location = work.get("primary_location") or {}
    source = primary_location.get("source") or {}
    best_location = work.get("best_oa_location") or {}
    open_access = work.get("open_access") or {}
    return {
        "openalex_id": work.get("id", ""),
        "doi": normalize_doi(work.get("doi")),
        "title": work.get("title") or work.get("display_name") or "",
        "authors": _author_names(work),
        "publication_date": work.get("publication_date") or "",
        "publication_year": work.get("publication_year") or "",
        "journal": source.get("display_name", "") if isinstance(source, dict) else "",
        "type": work.get("type", ""),
        "is_open_access": open_access.get("is_oa", "") if isinstance(open_access, dict) else "",
        "landing_page_url": best_location.get("landing_page_url") or primary_location.get("landing_page_url") or "",
        "pdf_url": best_location.get("pdf_url") or "",
        "cited_by_count": work.get("cited_by_count", ""),
        "abstract": reconstruct_abstract(work.get("abstract_inverted_index")),
        "matched_keywords": "; ".join(work.get("matched_keywords", [])),
    }


def save_csv(works: Iterable[dict[str, Any]], output_path: str | Path) -> int:
    """UTF-8 BOM CSV를 원자적으로 저장해 중도 실패 시 기존 파일을 보존합니다."""

    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [to_csv_row(work) for work in works]
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8-sig", newline="", dir=path.parent, delete=False
        ) as handle:
            temp_path = Path(handle.name)
            writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
            handle.flush()
            os.fsync(handle.fileno())
        temp_path.replace(path)
    except OSError as exc:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise OpenAlexError(f"CSV 파일을 저장할 수 없습니다: {path} ({exc})") from exc
    return len(rows)


def export_search_run(database: Any, search_run_id: str, output_path: str | Path) -> int:
    """DB에 저장된 검색 결과를 CSV로 내보내고 별도 산출물 상태를 기록합니다."""
    run = database.get_search(search_run_id)
    if not run or run["status"] != "completed":
        raise OpenAlexError(f"완료된 검색 실행을 찾을 수 없습니다: {search_run_id}")
    try:
        database.mark_search_export(search_run_id, "pending", str(output_path))
        count = save_csv(database.search_export_rows(search_run_id), output_path)
        database.mark_search_export(search_run_id, "completed", str(output_path))
    except Exception as exc:
        try:
            database.mark_search_export(search_run_id, "failed", str(output_path), str(exc))
        except Exception:
            pass
        raise OpenAlexError(f"검색은 DB에 저장됐지만 CSV 내보내기에 실패했습니다: {exc}") from exc
    return count


def main(argv: list[str] | None = None) -> int:
    """명령행에서 설정을 읽고 검색 결과를 CSV로 저장합니다."""

    parser = argparse.ArgumentParser(description="OpenAlex에서 논문을 검색해 CSV로 저장합니다.")
    parser.add_argument("--config", default="config.yaml", help="검색 설정 YAML 경로 (기본값: config.yaml)")
    parser.add_argument("--output", help="CSV 저장 위치 (설정 파일의 output_csv보다 우선)")
    parser.add_argument("--export-search-run", help="새 검색 없이 완료된 DB 검색 결과를 CSV로 다시 내보낼 실행 ID")
    args = parser.parse_args(argv)

    database = None
    search_run_id: str | None = None
    search_completed = False
    try:
        config = load_config(args.config)
        # 검색 실행 기록과 결과 논문을 요약 DB와 같은 파일에 저장합니다.
        from stat_research_ai.storage.database import DatabaseError, ResearchDatabase

        database = ResearchDatabase(config.database_path)
        output = Path(args.output) if args.output else config.output_csv
        if args.export_search_run:
            count = export_search_run(database, args.export_search_run, output)
            print(f"DB 검색 결과 {count}편을 내보냈습니다.")
            print(f"CSV: {output.resolve()}")
            return 0
        search_run_id = database.start_search(
            "openalex",
            {
                "keywords": list(config.keywords),
                "date_from": config.date_from.isoformat(),
                "date_to": config.date_to.isoformat(),
                "max_results": config.max_results,
            },
        )
        works = search_papers(config)
        database.finish_search(search_run_id, works)
        search_completed = True
        count = export_search_run(database, search_run_id, output)
    except (OpenAlexError, RuntimeError) as exc:
        if database is not None and search_run_id is not None and not search_completed:
            try:
                database.finish_search(search_run_id, status="failed", error=str(exc))
            except DatabaseError:
                pass
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    finally:
        if database is not None:
            database.close()

    print(f"검색 완료: {count}편의 중복 제거된 논문을 저장했습니다.")
    print(f"CSV: {output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
