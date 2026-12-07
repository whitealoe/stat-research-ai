"""대시보드 검색·요약 작업을 기존 모듈에 연결하는 서비스 함수."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import ollama
import sqlite3

from stat_research_ai.analysis.summarizer import (
    AnalysisStore,
    SummarizerConfig,
    SummarizerError,
    local_model_catalog,
    process_papers,
)
from stat_research_ai.sources.openalex import (
    OpenAlexClient,
    OpenAlexError,
    SearchConfig,
    save_csv,
    search_papers,
)
from stat_research_ai.storage.database import DatabaseError, ResearchDatabase


class DashboardError(RuntimeError):
    """대시보드에서 사용자에게 보여줄 작업 오류."""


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
        save_csv(papers, config.output_csv)
        database.finish_search(run_id, papers)
    except (OpenAlexError, DatabaseError, OSError, sqlite3.Error) as exc:
        try:
            database.finish_search(run_id, status="failed", error=str(exc))
        except DatabaseError:
            pass
        raise DashboardError(str(exc)) from exc
    return run_id, len(papers)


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
) -> dict[str, Any]:
    """선택한 논문을 로컬 Ollama로 분석해 기존 SQLite 캐시에 저장합니다."""

    if model not in config.available_models:
        raise DashboardError(f"설정에 등록되지 않은 모델입니다: {model}")
    paper = database.get_paper(paper_id)
    if not paper:
        raise DashboardError(f"논문을 찾을 수 없습니다: {paper_id}")
    active_client = client or ollama.Client(host=config.base_url, timeout=config.timeout_seconds)
    try:
        if model not in local_model_catalog(active_client):
            raise DashboardError(f"모델 '{model}'이 로컬 Ollama에 설치되어 있지 않습니다. 자동 다운로드하지 않습니다.")
        selected_config = replace(config, model=model)
        stats = process_papers(
            [_analysis_input(paper)],
            selected_config,
            database,
            ollama_client=active_client,
            role="general_summary",
        )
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
    return completed
