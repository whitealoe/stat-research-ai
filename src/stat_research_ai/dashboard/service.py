"""대시보드 검색·요약 작업을 기존 모듈에 연결하는 서비스 함수."""

from __future__ import annotations

from dataclasses import replace
from contextlib import contextmanager
from datetime import date
import fcntl
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Callable

import ollama
import sqlite3

from stat_research_ai.analysis.summarizer import (
    AnalysisCancelled,
    AnalysisStore,
    SummarizerConfig,
    SummarizerError,
    benchmark_models as _benchmark_models,
    local_model_catalog,
    process_papers,
)
from stat_research_ai.sources.openalex import (
    OpenAlexClient,
    OpenAlexError,
    SearchConfig,
    export_search_run,
    search_papers,
)
from stat_research_ai.sources.engine import search_all
from stat_research_ai.analysis.relevance import assess_papers
from stat_research_ai.storage.database import DatabaseError, ResearchDatabase
from stat_research_ai.pdf.fetcher import PDFDownloader, public_pdf_candidate
from stat_research_ai.pdf.parser import DoclingParser, PDFParser, PyMuPDFParser, page_sections
from stat_research_ai.pdf.repository import PDFRepository


class DashboardError(RuntimeError):
    """대시보드에서 사용자에게 보여줄 작업 오류."""


_OLLAMA_CALL_LOCK = threading.Lock()


@contextmanager
def serialized_ollama_call(wait_seconds: float = 5.0):
    """프로세스 내부 lock과 OS 파일 lock으로 로컬 Ollama 동시 호출을 막습니다."""
    if not _OLLAMA_CALL_LOCK.acquire(timeout=max(0.0, wait_seconds)):
        raise DashboardError("다른 세션에서 로컬 AI 작업 중입니다. 잠시 기다린 뒤 다시 시도하세요.")
    lock_handle = None
    try:
        lock_path = Path(tempfile.gettempdir()) / f"statresearch-ollama-{os.getuid()}.lock"
        lock_handle = lock_path.open("a", encoding="utf-8")
        deadline = time.monotonic() + max(0.0, wait_seconds)
        while True:
            try:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if time.monotonic() >= deadline:
                    raise DashboardError("다른 StatResearch AI 프로세스가 Ollama를 사용 중입니다. 작업 관리에서 상태를 확인하고 잠시 후 다시 시도하세요.") from exc
                time.sleep(0.05)
        yield
    finally:
        if lock_handle:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
            lock_handle.close()
        _OLLAMA_CALL_LOCK.release()


def _pdf_parser(settings: dict[str, Any]) -> PDFParser:
    """설정된 기본 또는 선택형 PDF 파서를 생성합니다."""
    parser_name = str(settings.get("parser", "pymupdf")).casefold()
    if parser_name == "pymupdf":
        return PyMuPDFParser(int(settings.get("max_pages", 500)),
                             bool(settings.get("remove_repeated_margin_lines", True)))
    if parser_name == "docling":
        return DoclingParser()
    raise DashboardError(f"지원하지 않는 PDF 파서입니다: {parser_name}")


def parse_keywords(text: str) -> tuple[str, ...]:
    """여러 줄·쉼표·세미콜론으로 입력된 관심 분야를 중복 없이 반환합니다."""

    values = [part.strip() for line in text.splitlines() for part in line.replace(";", ",").split(",")]
    keywords = tuple(dict.fromkeys(value for value in values if value))
    if not keywords:
        raise DashboardError("검색할 관심 분야나 키워드를 한 개 이상 입력하세요.")
    return keywords


def make_search_config(
    base: SearchConfig,
    keywords_text: str,
    date_from: date,
    date_to: date,
    max_results: int,
) -> SearchConfig:
    """화면에서 고른 분야·기간·결과 수를 기존 OpenAlex 설정에 적용합니다."""

    if date_from > date_to:
        raise DashboardError("검색 시작일은 종료일보다 늦을 수 없습니다.")
    if not 1 <= max_results <= 10_000:
        raise DashboardError("최대 논문 수는 1~10,000 사이로 설정하세요.")
    return replace(
        base,
        keywords=parse_keywords(keywords_text),
        date_from=date_from,
        date_to=date_to,
        max_results=max_results,
    )


def perform_search(
    config: SearchConfig,
    database: ResearchDatabase,
    client: OpenAlexClient | None = None,
) -> tuple[str, int]:
    """기존 OpenAlex 검색기를 호출하고 CSV와 SQLite 검색 이력을 저장합니다."""

    query = {
        "keywords": list(config.keywords),
        "date_from": config.date_from.isoformat(),
        "date_to": config.date_to.isoformat(),
        "max_results": config.max_results,
    }
    try:
        run_id = database.start_search("openalex", query)
    except (DatabaseError, sqlite3.Error) as exc:
        raise DashboardError(str(exc)) from exc
    try:
        papers = search_papers(config, client=client)
        database.finish_search(run_id, papers)
    except (OpenAlexError, DatabaseError, OSError, sqlite3.Error) as exc:
        try:
            database.finish_search(run_id, status="failed", error=str(exc))
        except DatabaseError:
            pass
        raise DashboardError(str(exc)) from exc
    try:
        export_search_run(database, run_id, config.output_csv)
    except OpenAlexError as exc:
        raise DashboardError(f"검색 데이터는 SQLite에 저장됐지만 CSV 내보내기에 실패했습니다. 검색 이력에서 다시 내보낼 수 있습니다. {exc}") from exc
    return run_id, len(papers)


def perform_multi_search(config: SearchConfig, database: ResearchDatabase, *,
                         source_names: tuple[str, ...], source_weights: dict[str, float],
                         keyword_weights: dict[str, float] | None = None,
                         keyword_limits: dict[str, int] | None = None,
                         per_keyword_limit: int | None = None,
                         cache_ttl_hours: float = 24) -> tuple[str, int, list[dict[str, Any]]]:
    """다중 출처 검색을 실행하고 provider별 상태를 반환합니다."""
    try:
        run_id, papers, source_runs = search_all(config, database, source_names=source_names,
            source_weights=source_weights, keyword_weights=keyword_weights, keyword_limits=keyword_limits,
            per_keyword_limit=per_keyword_limit, cache_ttl_hours=cache_ttl_hours)
        if not papers:
            raise DashboardError("검색 결과가 없습니다. 출처별 상태를 확인하세요.")
        return run_id, len(papers), source_runs
    except (DatabaseError, sqlite3.Error) as exc:
        raise DashboardError(str(exc)) from exc


def evaluate_search_run(database: ResearchDatabase, run_id: str, query: str, keywords: tuple[str, ...],
                        *, model: str, base_url: str, timeout_seconds: float,
                        weights: dict[str, float], max_ai_candidates: int,
                        embedding_model: str | None = None, recency_half_life_days: float = 1095,
                        client: Any | None = None) -> dict[str, Any]:
    """검색 실행의 저장 결과에 로컬 관련성 평가를 적용합니다."""
    papers = database.search_results(run_id)
    try:
        with serialized_ollama_call():
            active_client = client or ollama.Client(host=base_url, timeout=timeout_seconds)
            if model not in local_model_catalog(active_client):
                raise DashboardError(f"관련성 모델 '{model}'이 로컬 Ollama에 설치되어 있지 않습니다. 자동 다운로드하지 않습니다.")
            return assess_papers(papers, query, keywords, database, model=model, base_url=base_url,
                timeout_seconds=timeout_seconds, weights=weights, max_ai_candidates=max_ai_candidates,
                embedding_model=embedding_model or None, recency_half_life_days=recency_half_life_days, client=active_client)
    except Exception as exc:
        raise DashboardError(f"관련성 평가에 실패했습니다: {exc}") from exc


def retry_search_export(database: ResearchDatabase, search_run_id: str, output_path: Path) -> int:
    """완료된 검색 결과를 DB에서 다시 CSV로 만듭니다."""
    try:
        return export_search_run(database, search_run_id, output_path)
    except (OpenAlexError, DatabaseError, OSError, sqlite3.Error) as exc:
        raise DashboardError(str(exc)) from exc


def _analysis_input(paper: dict[str, Any]) -> dict[str, Any]:
    """DB 논문 레코드를 기존 초록·본문 분석기의 입력 구조로 만듭니다."""

    metadata = paper.get("metadata", {})
    metadata = metadata if isinstance(metadata, dict) else {}
    normalized = dict(metadata)
    normalized.update(
        {
            "doi": paper.get("doi") or metadata.get("doi", ""),
            "title": paper.get("title") or metadata.get("title", ""),
            "authors": paper.get("authors") or metadata.get("authors", ""),
            "publication_date": paper.get("publication_date") or metadata.get("publication_date", ""),
            "journal": paper.get("journal") or metadata.get("journal", ""),
            "abstract": paper.get("abstract") or metadata.get("abstract", ""),
            "full_text": paper.get("full_text") or metadata.get("full_text", ""),
            "sections": paper.get("sections") or [],
            "pages": paper.get("pages") or [],
        }
    )
    if not normalized.get("openalex_id") and str(metadata.get("id", "")).startswith("https://openalex.org/"):
        normalized["openalex_id"] = metadata["id"]
    return normalized


def summarize_paper(
    database: AnalysisStore,
    paper_id: str,
    config: SummarizerConfig,
    model: str,
    client: Any | None = None,
    scope: str = "abstract",
    analysis_mode: str = "deep",
    progress_callback: Callable[[dict[str, Any]], bool | None] | None = None,
) -> dict[str, Any]:
    """선택한 논문의 초록 또는 확보한 원문을 로컬 Ollama로 분석합니다."""

    if model not in config.available_models:
        raise DashboardError(f"설정에 등록되지 않은 모델입니다: {model}")
    paper = database.get_paper(paper_id)
    if not paper:
        raise DashboardError(f"논문을 찾을 수 없습니다: {paper_id}")
    active_client = client or ollama.Client(host=config.base_url, timeout=config.timeout_seconds)
    if scope not in {"abstract", "full_text"}:
        raise DashboardError("분석 범위는 abstract 또는 full_text여야 합니다.")
    analysis_paper = _analysis_input(paper)
    if scope == "full_text":
        parsed = PDFRepository(database).parsed(paper_id)
        if not parsed:
            raise DashboardError("파싱된 원문 PDF가 없습니다. 초록 분석을 선택하거나 PDF를 먼저 확보하세요.")
        source_sections = page_sections(parsed) or parsed.get("sections", [])
        analysis_paper["sections"] = [{"section": item.get("name"), "text": item.get("text"),
                               "page_start": item.get("page_start"), "page_end": item.get("page_end")}
                              for item in source_sections]
        analysis_paper["full_text"] = ""
        analysis_paper["pdf_warnings"] = parsed.get("warnings", [])
    else:
        analysis_paper["sections"] = []
        analysis_paper["full_text"] = ""
        analysis_paper["pages"] = []
    if analysis_mode == "quick":
        analysis_paper["sections"] = []
        analysis_paper["pages"] = []
        analysis_paper["full_text"] = ""
        scope = "abstract"
    elif analysis_mode not in {"standard", "deep"}:
        raise DashboardError("분석 모드는 quick, standard, deep 중에서 선택하세요.")
    try:
        with serialized_ollama_call():
            model_info = local_model_catalog(active_client).get(model)
            if model_info is None:
                raise DashboardError(f"모델 '{model}'이 로컬 Ollama에 설치되어 있지 않습니다. 자동 다운로드하지 않습니다.")
            selected_config = replace(config, model=model)
            stats = process_papers(
                [analysis_paper],
                selected_config,
                database,
                ollama_client=active_client,
                role="general_summary",
                analysis_mode=analysis_mode,
                progress_callback=progress_callback,
                model_digest=model_info.get("digest"),
            )
    except AnalysisCancelled:
        raise
    except (SummarizerError, DatabaseError, sqlite3.Error) as exc:
        raise DashboardError(str(exc)) from exc
    if stats.failed:
        latest_error = database.connection.execute(
            "SELECT last_error FROM paper_analyses WHERE paper_id=? ORDER BY updated_at DESC LIMIT 1",
            (paper_id,),
        ).fetchone()
        raise DashboardError(latest_error["last_error"] if latest_error and latest_error["last_error"] else "요약 분석에 실패했습니다.")
    rows = database.analysis_results(paper_id)
    completed = next((row for row in rows if row["status"] == "completed"), None)
    if not completed:
        raise DashboardError("분석이 완료됐지만 결과를 찾지 못했습니다.")
    completed["cache_reused"] = bool(stats.skipped)
    if stats.profiles:
        completed["chunk_cache_hit_rate"] = stats.profiles[0].get("chunk_cache_hit_rate", 0.0)
    return completed


def installed_ollama_models(config: SummarizerConfig) -> dict[str, dict[str, Any]]:
    """로컬 Ollama에 설치된 모델 목록을 lock 아래에서 읽습니다."""
    try:
        with serialized_ollama_call():
            client = ollama.Client(host=config.base_url, timeout=config.timeout_seconds)
            return local_model_catalog(client)
    except Exception as exc:
        raise DashboardError(f"Ollama 모델 목록을 읽지 못했습니다: {exc}") from exc


def benchmark_paper_models(database: AnalysisStore, paper_id: str, config: SummarizerConfig,
                           models: list[str], scope: str = "abstract",
                           client: Any | None = None) -> list[dict[str, Any]]:
    """선택 논문의 초록 또는 파싱된 원문을 기존 순차 벤치마크기에 전달합니다."""
    if scope not in {"abstract", "full_text"}:
        raise DashboardError("벤치마크 범위는 abstract 또는 full_text여야 합니다.")
    paper = database.get_paper(paper_id)
    if not paper:
        raise DashboardError(f"논문을 찾을 수 없습니다: {paper_id}")
    benchmark_input = _analysis_input(paper)
    if scope == "full_text":
        parsed = PDFRepository(database).parsed(paper_id)
        if not parsed:
            raise DashboardError("원문 벤치마크에는 먼저 다운로드·파싱된 공개 PDF가 필요합니다.")
        sections = page_sections(parsed) or parsed.get("sections", [])
        benchmark_input["sections"] = [{"section": row.get("name"), "text": row.get("text"),
            "page_start": row.get("page_start"), "page_end": row.get("page_end")} for row in sections]
        benchmark_input["pages"] = parsed.get("pages", [])
        benchmark_input["full_text"] = ""
        benchmark_input["parser_version"] = parsed.get("parser_version")
        benchmark_input["pdf_warnings"] = parsed.get("warnings", [])
    else:
        benchmark_input["sections"] = []
        benchmark_input["pages"] = []
        benchmark_input["full_text"] = ""
    try:
        with serialized_ollama_call():
            return _benchmark_models(benchmark_input, config, models, client)
    except Exception as exc:
        raise DashboardError(f"모델 벤치마크에 실패했습니다: {exc}") from exc


def acquire_paper_pdf(database: AnalysisStore, paper_id: str, pdf_settings: dict[str, Any]) -> dict[str, Any]:
    """허용된 공개 출처에서만 PDF를 받거나 기존 해시 저장본을 재사용합니다."""
    paper = database.get_paper(paper_id)
    if not paper:
        raise DashboardError(f"논문을 찾을 수 없습니다: {paper_id}")
    repository = PDFRepository(database)
    current = repository.latest(paper_id)
    if current and Path(current.get("file_path") or "").exists():
        if current.get("status") == "parsed":
            return current
        # 같은 파일을 다시 내려받지 않고 기존 해시 파일의 파싱만 재시도합니다.
        from stat_research_ai.pdf.fetcher import PDFAsset
        asset = PDFAsset(current["sha256"], Path(current["file_path"]),
                         current.get("size_bytes") or Path(current["file_path"]).stat().st_size,
                         current.get("source_url", ""), current.get("source", "public"))
        try:
            parsed = _pdf_parser(pdf_settings).parse(current["file_path"])
            repository.save(paper_id, asset, parsed)
            return repository.latest(paper_id) or {}
        except Exception as exc:
            repository.save(paper_id, asset, error=str(exc))
            raise DashboardError(f"저장된 PDF 파싱 실패: {exc}") from exc
    candidate = public_pdf_candidate(paper)
    if not candidate:
        raise DashboardError("확인된 공개 arXiv 또는 OpenAlex OA PDF가 없습니다. 공개 논문 PDF를 직접 업로드할 수 있습니다.")
    url, source = candidate
    downloader = PDFDownloader(pdf_settings.get("storage_path", "data/pdf"),
                                int(pdf_settings.get("max_size_mb", 50)),
                                float(pdf_settings.get("timeout_seconds", 30)),
                                int(pdf_settings.get("max_redirects", 5)))
    try:
        asset = downloader.download(url, source)
    except Exception as exc:
        repository.record_failure(paper_id, source, url, str(exc))
        raise DashboardError(f"PDF 다운로드 실패: {exc}") from exc
    repository.save(paper_id, asset)
    try:
        parsed = _pdf_parser(pdf_settings).parse(str(asset.path))
        repository.save(paper_id, asset, parsed)
    except Exception as exc:
        repository.save(paper_id, asset, error=str(exc))
        raise DashboardError(f"PDF 수집 또는 파싱 실패: {exc}") from exc
    return repository.latest(paper_id) or {}


def upload_paper_pdf(database: AnalysisStore, paper_id: str, data: bytes,
                     filename: str, content_type: str | None, pdf_settings: dict[str, Any]) -> dict[str, Any]:
    """사용자가 고른 PDF를 검증·파싱한 뒤 로컬 DB에 등록합니다."""
    downloader = PDFDownloader(pdf_settings.get("storage_path", "data/pdf"), int(pdf_settings.get("max_size_mb", 50)))
    repository = PDFRepository(database)
    asset = downloader.save_upload(data, filename, content_type)
    repository.save(paper_id, asset, original_filename=Path(filename).name)
    try:
        parsed = _pdf_parser(pdf_settings).parse(str(asset.path))
        repository.save(paper_id, asset, parsed, original_filename=Path(filename).name)
    except Exception as exc:
        repository.save(paper_id, asset, original_filename=Path(filename).name, error=str(exc))
        raise DashboardError(f"업로드 PDF 검증 또는 파싱 실패: {exc}") from exc
    return repository.latest(paper_id) or {}
