"""Streamlit 웹 대시보드 화면."""

from __future__ import annotations

import os
import hashlib
import json
import sqlite3
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import streamlit as st
import yaml

from stat_research_ai.analysis.summarizer import (AnalysisCancelled, AnalysisStore, LIST_FIELDS, PROMPT_VERSION, SummarizerError,
    load_config as load_summarizer_config, save_jsonl_records)
from stat_research_ai.dashboard.reporting import FIELD_LABELS, build_csv_report, build_markdown_report
from stat_research_ai.dashboard.service import (
    DashboardError,
    make_search_config,
    perform_search,
    summarize_paper,
    retry_search_export,
    perform_multi_search,
    evaluate_search_run,
    parse_keywords,
    acquire_paper_pdf,
    upload_paper_pdf,
    benchmark_paper_models,
    installed_ollama_models,
)
from stat_research_ai.dashboard.jobs import JobCancelled, JobQueue, start_worker
from stat_research_ai.dashboard.health import inspect_system
from stat_research_ai.analysis.relevance import ranking_metrics
from stat_research_ai.sources.openalex import OpenAlexError, load_config as load_search_config
from stat_research_ai.storage.database import DatabaseError
from stat_research_ai.pdf.repository import PDFRepository
from stat_research_ai.analysis.quality import (
    FIELDS as QUALITY_FIELDS, QualityEvaluationStore, aggregate_by_model,
    export_evaluation, load_benchmark_jsonl, run_evaluation,
)


MENU_OPTIONS = ("대시보드", "논문 검색", "논문 보관함", "AI 분석", "분석 검토", "모델 평가", "작업 관리", "환경 설정")


def _benchmark_job_output(config: Any, job_id: str) -> Path:
    """대시보드 벤치마크 실행마다 서로 분리된 JSONL 산출물 경로를 만듭니다."""
    return config.benchmark_output_jsonl.parent / "dashboard_benchmarks" / f"{job_id}.jsonl"


def _append_benchmark_results(path: Path, records: list[dict[str, Any]]) -> None:
    """중단 후 항목 재실행 시 같은 논문·모델 레코드를 중복 추가하지 않습니다."""
    prior = []
    if path.exists():
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    try:
                        prior.append(json.loads(line))
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"기존 벤치마크 JSONL이 손상되었습니다. {path}를 확인하세요.") from exc
    replace_keys = {(row.get("paper_id"), row.get("model"), row.get("input_sha256")) for row in records}
    retained = [row for row in prior if (row.get("paper_id"), row.get("model"), row.get("input_sha256")) not in replace_keys]
    save_jsonl_records([*retained, *records], path)


def _queued_job_handler(database_path: Path, config_path: Path):
    """worker thread에서 새 연결을 열어 기존 검색·분석 서비스를 호출합니다."""
    def handle(claimed: dict[str, Any]) -> dict[str, Any]:
        item = claimed["item"]
        if claimed["job_type"] == "analysis":
            config = load_summarizer_config(config_path)
            def report_progress(progress: dict[str, Any]) -> bool:
                with JobQueue(database_path) as queue:
                    if queue.cancellation_requested(claimed["job_id"]):
                        return True
                    queue.log("info", "analysis_progress",
                        f"{progress.get('phase')} {progress.get('processed')}/{progress.get('total')} · "
                        f"{progress.get('section')} · 약 {progress.get('elapsed_seconds')}초 경과 · "
                        f"{'캐시 적중' if progress.get('cache_hit') else 'AI 처리'}",
                        job_id=claimed["job_id"], item_id=claimed["item_id"], details=progress)
                return False
            with AnalysisStore(database_path) as database:
                try:
                    result = summarize_paper(database, item["paper_id"], config, item["model"],
                        scope=item["scope"], analysis_mode=item.get("analysis_mode", config.analysis_mode),
                        progress_callback=report_progress)
                except AnalysisCancelled as exc:
                    raise JobCancelled(str(exc)) from exc
            return {"paper_id": item["paper_id"], "model": result.get("model"),
                    "scope": result.get("analysis_scope"), "analysis_mode": item.get("analysis_mode", config.analysis_mode),
                    "cache_reused": result.get("cache_reused", False),
                    "chunk_cache_hit_rate": result.get("chunk_cache_hit_rate", 0.0)}
        if claimed["job_type"] == "search":
            search_config = load_search_config(config_path)
            summary_config = load_summarizer_config(config_path)
            query = claimed["payload"]
            selected = make_search_config(search_config, query["keywords"], date.fromisoformat(query["date_from"]),
                                          date.fromisoformat(query["date_to"]), int(query["max_results"]))
            raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
            options = raw.get("search", {})
            relevance_error = None
            with AnalysisStore(database_path) as database:
                run_id, count, _ = perform_multi_search(
                    selected, database, source_names=tuple(query["sources"]),
                    source_weights=options.get("source_weights", {}),
                    keyword_weights=options.get("keyword_weights", {}),
                    keyword_limits=options.get("keyword_limits", {}),
                    cache_ttl_hours=float(options.get("cache_ttl_hours", 24)),
                    per_keyword_limit=int(options.get("per_keyword_limit", selected.max_results)))
                relevance = options.get("relevance", {})
                if count and relevance.get("auto_evaluate_after_search", False):
                    try:
                        evaluate_search_run(database, run_id, ", ".join(selected.keywords), selected.keywords,
                            model=summary_config.relevance_model, base_url=summary_config.base_url,
                            timeout_seconds=summary_config.timeout_seconds,
                            weights=relevance.get("weights", {}),
                            max_ai_candidates=int(relevance.get("max_ai_candidates", 10)),
                            embedding_model=relevance.get("embedding_model"),
                            recency_half_life_days=float(relevance.get("recency_half_life_days", 1095)))
                    except DashboardError as exc:
                        relevance_error = str(exc)
                if count:
                    from stat_research_ai.sources.openalex import export_search_run
                    export_search_run(database, run_id, selected.output_csv)
            if relevance_error:
                with JobQueue(database_path) as queue:
                    queue.log("warning", "relevance_failed", f"검색 결과는 저장됐지만 관련성 평가에 실패했습니다: {relevance_error}", job_id=claimed["job_id"])
            return {"search_run_id": run_id, "result_count": count, "relevance_error": relevance_error}
        if claimed["job_type"] == "relevance":
            summary_config = load_summarizer_config(config_path)
            raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
            options = raw.get("search", {}).get("relevance", {})
            with AnalysisStore(database_path) as database:
                stats = evaluate_search_run(database, item["search_run_id"], item["query"], tuple(item["keywords"]),
                    model=item["model"], base_url=summary_config.base_url,
                    timeout_seconds=summary_config.timeout_seconds, weights=options.get("weights", {}),
                    max_ai_candidates=int(options.get("max_ai_candidates", 10)),
                    embedding_model=options.get("embedding_model") or None,
                    recency_half_life_days=float(options.get("recency_half_life_days", 1095)))
            return {"search_run_id": item["search_run_id"], "evaluated_candidates": stats["evaluated_candidates"], "ai_calls": stats["ai_calls"]}
        if claimed["job_type"] == "benchmark":
            config = load_summarizer_config(config_path)
            with AnalysisStore(database_path) as database:
                results = benchmark_paper_models(database, item["paper_id"], config, [item["model"]], scope=item["scope"])
            for result in results:
                result["paper_id"] = item["paper_id"]
                result["benchmark_job_id"] = claimed["job_id"]
            output_path = _benchmark_job_output(config, claimed["job_id"])
            _append_benchmark_results(output_path, results)
            result = results[0]
            if result.get("status") in {"error", "unload_error"}:
                raise DashboardError(result.get("error") or "벤치마크 모델 실행 오류")
            return {"paper_id": item["paper_id"], "model": item["model"], "status": result.get("status"),
                    "output_path": str(output_path), "metrics": result.get("metrics", {})}
        raise DashboardError(f"지원하지 않는 작업 유형입니다: {claimed['job_type']}")
    return handle


def _enqueue_analysis(database: AnalysisStore, paper_id: str, model: str, scope: str,
                      analysis_mode: str = "deep") -> tuple[str, bool]:
    if analysis_mode not in {"quick", "standard", "deep"}:
        raise ValueError("지원하지 않는 분석 모드입니다.")
    queue = JobQueue(database.path)
    try:
        return queue.enqueue("analysis", {"model": model, "scope": scope, "analysis_mode": analysis_mode},
            [{"item_key": paper_id, "paper_id": paper_id, "model": model, "scope": scope,
              "analysis_mode": analysis_mode}],
            idempotency_key=hashlib.sha256(f"analysis:{paper_id}:{model}:{scope}:{analysis_mode}".encode()).hexdigest())
    finally:
        queue.close()


def _resume_worker_if_needed(database_path: Path, config_path: Path) -> None:
    """대기/중단 작업이 있을 때만 프로세스 worker를 시작합니다."""
    queue = JobQueue(database_path)
    try:
        active = queue.db.execute("SELECT 1 FROM research_jobs WHERE status IN ('pending','running') LIMIT 1").fetchone()
    finally:
        queue.close()
    if active:
        start_worker(database_path, _queued_job_handler(database_path, config_path))


def _validated_paper_url(value: Any) -> tuple[str, str] | None:
    """논문 외부 링크는 http/https 및 정상 hostname을 만족할 때만 허용합니다."""
    parsed = urlsplit(str(value or ""))
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname or parsed.username:
        return None
    return parsed.geturl(), parsed.hostname


def _load_project_settings() -> tuple[Any, Any, Path]:
    """설정 파일에서 검색·분석 설정과 설정 경로를 읽습니다."""

    config_path = Path(os.environ.get("STATRESEARCH_CONFIG", "config.yaml"))
    return load_search_config(config_path), load_summarizer_config(config_path), config_path


def _display_analysis(analysis: dict[str, Any]) -> None:
    """구조화 요약 필드와 원문 근거를 화면에 표시합니다."""

    for field, label in FIELD_LABELS.items():
        value = analysis.get(field, "확인 불가")
        with st.expander(label, expanded=field in {"research_purpose", "main_results"}):
            if isinstance(value, list):
                for item in value:
                    st.text(f"• {item}")
            else:
                st.text(value)
            evidence = [item for item in analysis.get("evidence", []) if item.get("field") == field]
            if evidence:
                st.caption("인용 문자열 일치 확인 · 의미적 정확성은 별도 검토 필요")
                for item in evidence:
                    location = item.get("section") or "섹션 정보 없음"
                    if item.get("page_start") is not None:
                        location += f", p. {item['page_start']}"
                        if item.get("page_end") not in (None, item.get("page_start")):
                            location += f"–{item['page_end']}"
                    st.text(f"원문 근거 ({location}): “{item.get('quote', '')}”")
    evidence = analysis.get("evidence", [])
    if evidence:
        st.caption("인용 문자열이 입력 텍스트에서 발견된 사실과 주장의 의미적 정확성은 서로 다른 검증 항목입니다.")


def _paper_label(paper: dict[str, Any]) -> str:
    """선택 상자에 제목·연도·DOI 일부를 간결히 표시합니다."""

    year = str(paper.get("publication_year") or paper.get("publication_date", "")[:4] or "연도 미상")
    status = "★ " if paper.get("is_favorite") else ""
    return f"{status}{paper.get('title') or '제목 없음'} · {year}"


def _sync_citation_page(paper_id: str) -> None:
    """선택한 AI 근거 페이지를 원문 페이지 선택기로 전달합니다."""
    jump_key = f"pdf_citation_jump_{paper_id}"
    page_key = f"pdf_page_choice_{paper_id}"
    if jump_key in st.session_state:
        st.session_state[page_key] = st.session_state[jump_key]


def _preferences_path(database: AnalysisStore) -> Path:
    """대시보드 UI 기본값을 DB 파일 옆 별도 JSON으로 저장합니다."""
    return Path(database.path).parent / "dashboard_preferences.json"


def _load_preferences(path: Path) -> dict[str, Any]:
    """UI 기본값을 읽고 파일이 없거나 깨졌으면 빈 설정으로 시작합니다."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            return {}
        if not isinstance(value.get("keywords"), str):
            value.pop("keywords", None)
        for field in ("date_from", "date_to"):
            try:
                date.fromisoformat(value[field])
            except (KeyError, TypeError, ValueError):
                value.pop(field, None)
        try:
            maximum = int(value["max_results"])
            if not 1 <= maximum <= 10_000:
                raise ValueError
            value["max_results"] = maximum
        except (KeyError, TypeError, ValueError):
            value.pop("max_results", None)
        if not isinstance(value.get("sources"), list):
            value.pop("sources", None)
        else:
            value["sources"] = [item for item in value["sources"] if item in {"openalex", "pubmed", "arxiv"}]
        if not isinstance(value.get("default_model"), str):
            value.pop("default_model", None)
        return value
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_preferences(path: Path, value: dict[str, Any]) -> Path | None:
    """임시 파일 교체로 UI 설정을 저장하고 기존 설정은 시각이 붙은 백업으로 보존합니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if path.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
        backup = path.with_name(f"{path.name}.bak-{stamp}")
        backup.write_bytes(path.read_bytes())
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return backup


def _persist_search_input(field: str, widget_key: str) -> None:
    """검색 위젯이 다른 메뉴에서 숨겨져도 마지막 입력값을 세션에 보존합니다."""
    context = dict(st.session_state.get("search_context", {}))
    value = st.session_state.get(widget_key)
    if isinstance(value, date):
        value = value.isoformat()
    context[field] = value
    st.session_state["search_context"] = context


def _route_to_paper(paper_id: str, menu: str) -> None:
    """검색·보관함에서 선택한 논문을 저장하고 대상 메뉴로 이동합니다."""
    st.session_state["active_paper_id"] = paper_id
    st.session_state["app_menu"] = menu
    target_widget = {"논문 보관함": "selected_paper_id", "AI 분석": "analysis_paper_picker",
                     "분석 검토": "review_paper_picker"}.get(menu)
    if target_widget:
        st.session_state[target_widget] = paper_id
    if menu == "논문 보관함":
        st.session_state["paper_text_filter"] = ""


def _render_sidebar(search_config: Any, summarizer_config: Any, database: AnalysisStore,
                    config_path: Path, preferences: dict[str, Any]) -> tuple[str, str]:
    """메뉴 이동과 선택된 화면의 검색·모델 입력을 표시합니다."""

    st.sidebar.header("작업 공간")
    menu = st.sidebar.radio("메뉴", MENU_OPTIONS, key="app_menu", label_visibility="collapsed")
    raw_settings = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    st.session_state["_project_settings"] = raw_settings
    st.session_state["_pdf_settings"] = raw_settings.get("pdf", {})
    search_options = raw_settings.get("search", {})
    st.session_state["_search_options"] = search_options

    search_context = dict(st.session_state.get("search_context", {}))
    if menu == "논문 검색":
        st.sidebar.divider()
        st.sidebar.subheader("검색 조건")
        initial = {
            "keywords": preferences.get("keywords", "\n".join(search_config.keywords)),
            "date_from": preferences.get("date_from", search_config.date_from.isoformat()),
            "date_to": preferences.get("date_to", search_config.date_to.isoformat()),
            "max_results": preferences.get("max_results", search_config.max_results),
            "sources": preferences.get("sources", search_options.get("enabled_sources", ["openalex", "pubmed", "arxiv"])),
        }
        initial.update(search_context)
        defaults = {
            "search_keywords_widget": initial["keywords"],
            "search_from_widget": date.fromisoformat(str(initial["date_from"])),
            "search_to_widget": date.fromisoformat(str(initial["date_to"])),
            "search_limit_widget": int(initial["max_results"]),
            "search_sources_widget": list(initial["sources"]),
        }
        for key, value in defaults.items():
            if key not in st.session_state:
                st.session_state[key] = value
        st.sidebar.text_area("관심 분야 및 검색 키워드", key="search_keywords_widget", height=150,
            help="여러 분야는 줄바꿈, 쉼표 또는 세미콜론으로 구분합니다.",
            on_change=_persist_search_input, args=("keywords", "search_keywords_widget"))
        date_cols = st.sidebar.columns(2)
        date_cols[0].date_input("시작일", key="search_from_widget",
            on_change=_persist_search_input, args=("date_from", "search_from_widget"))
        date_cols[1].date_input("종료일", key="search_to_widget",
            on_change=_persist_search_input, args=("date_to", "search_to_widget"))
        st.sidebar.number_input("최대 논문 수", min_value=1, max_value=10_000, step=5,
            key="search_limit_widget", on_change=_persist_search_input,
            args=("max_results", "search_limit_widget"))
        st.sidebar.multiselect("검색 출처", ["openalex", "pubmed", "arxiv"],
            key="search_sources_widget", on_change=_persist_search_input,
            args=("sources", "search_sources_widget"))
        if st.sidebar.button("논문 검색", type="primary", width="stretch", key="run_search"):
            try:
                selected_search = make_search_config(
                    search_config,
                    st.session_state["search_keywords_widget"],
                    st.session_state["search_from_widget"],
                    st.session_state["search_to_widget"],
                    int(st.session_state["search_limit_widget"]),
                )
                sources = tuple(st.session_state["search_sources_widget"])
                if not sources:
                    raise DashboardError("검색 출처를 한 개 이상 선택하세요. 왼쪽 ‘검색 출처’에서 선택할 수 있습니다.")
                query = {"keywords": "\n".join(selected_search.keywords),
                         "date_from": selected_search.date_from.isoformat(), "date_to": selected_search.date_to.isoformat(),
                         "max_results": selected_search.max_results, "sources": list(sources),
                         "model": summarizer_config.relevance_model if search_options.get("relevance", {}).get("auto_evaluate_after_search", False) else None}
                queue = JobQueue(database.path)
                try:
                    job_id, created = queue.enqueue("search", query, [{"item_key": "search", **query}])
                finally:
                    queue.close()
                start_worker(database.path, _queued_job_handler(database.path, config_path))
                st.session_state["search_context"] = query
                st.sidebar.success(f"검색 작업 {'대기열에 추가' if created else '이미 대기 중'} · {job_id[:8]} · ‘작업 관리’에서 진행 상태 확인")
            except (DashboardError, OpenAlexError, DatabaseError, OSError, ValueError, sqlite3.Error) as exc:
                st.sidebar.error(f"검색 작업을 등록하지 못했습니다: {exc}\n확인: 키워드·날짜·출처와 SQLite 쓰기 권한을 확인하세요.")

    st.sidebar.divider()
    if "selected_model" not in st.session_state:
        preferred = preferences.get("default_model", summarizer_config.model)
        st.session_state["selected_model"] = preferred if preferred in summarizer_config.available_models else summarizer_config.available_models[0]
    selected_model = st.sidebar.selectbox("요약 모델", options=summarizer_config.available_models, key="selected_model")
    st.sidebar.caption("선택 모델은 로컬 Ollama에서 확인합니다. 자동 다운로드하지 않습니다.")
    return menu, selected_model


def _render_quality_evaluation(database: AnalysisStore, papers: list[dict[str, Any]], config: Any,
                               config_path: Path, expanded: bool = False) -> None:
    """모델 벤치마크, 사람 검증 골드셋, 공식 정확도 평가를 제공합니다."""
    gold_table = database.connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_gold_sets'").fetchone()
    old_gold_cols = ({row["name"] for row in database.connection.execute("PRAGMA table_info(analysis_gold_sets)")}
                     if gold_table else set())
    revisions = database.connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_gold_revisions'").fetchone()
    old_revision_cols = ({row["name"] for row in database.connection.execute("PRAGMA table_info(analysis_gold_revisions)")}
                         if revisions else set())
    needs_backup = (not gold_table or not revisions or "topic_area" not in old_gold_cols
                    or "field_references_json" not in old_gold_cols or "topic_area" not in old_revision_cols
                    or "field_references_json" not in old_revision_cols)
    backup_path = None
    if needs_backup and Path(database.path).exists():
        backup_dir = Path(database.path).parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
        backup_path = backup_dir / f"papers_before_phase_2_4_4_{stamp}.db"
        target = sqlite3.connect(backup_path)
        try:
            database.connection.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError(f"스키마 변경 전 DB 백업 검증 실패: {backup_path}")
        finally:
            target.close()
    quality = QualityEvaluationStore(database.connection)
    with st.expander("모델 벤치마크 및 통계학 논문 품질 평가", expanded=expanded):
        if backup_path:
            st.caption(f"스키마 추가 전 온라인 백업 검증 완료: {backup_path}")
        if not papers:
            st.info("논문 보관함에 논문을 저장한 뒤 벤치마크 또는 골드셋을 만들 수 있습니다.")
            return
        labels = {field: FIELD_LABELS.get(field, field) for field in QUALITY_FIELDS}
        paper_ids = [paper["paper_id"] for paper in papers]
        paper_by_id = {paper["paper_id"]: paper for paper in papers}
        tabs = st.tabs(["모델 벤치마크", "골드셋 관리", "정확도 평가"])

        with tabs[0]:
            st.subheader("동일 논문 대응 벤치마크")
            st.caption("모델은 순차 실행됩니다. 설치된 모델만 선택할 수 있으며 메모리 여유가 부족한 모델은 로드하지 않고 상태로 기록합니다.")
            if st.button("설치된 Ollama 모델 확인", key="quality_refresh_models"):
                try:
                    st.session_state["quality_model_catalog"] = installed_ollama_models(config)
                    st.session_state["quality_model_error"] = None
                except DashboardError as exc:
                    st.session_state["quality_model_error"] = str(exc)
            if st.session_state.get("quality_model_error"):
                st.error(f"{st.session_state['quality_model_error']}\n확인: Ollama 실행 상태와 localhost 연결을 확인하세요.")
            catalog = st.session_state.get("quality_model_catalog", {})
            installed_models = [model for model in config.available_models if model in catalog]
            if catalog:
                st.dataframe([{"모델": model, "크기(bytes)": catalog[model].get("size"),
                               "설정 허용": model in config.available_models} for model in catalog],
                             hide_index=True, width="stretch")
            benchmark_paper = st.selectbox("벤치마크 논문", paper_ids,
                format_func=lambda value: paper_by_id[value].get("title") or value, key="quality_benchmark_paper")
            benchmark_scope_label = st.radio("벤치마크 입력", ["초록", "PDF 원문"], horizontal=True, key="quality_benchmark_scope")
            benchmark_scope = "abstract" if benchmark_scope_label == "초록" else "full_text"
            selected_models = st.multiselect("설치된 모델 선택", installed_models, key="quality_selected_models",
                help="선택한 논문과 동일한 입력으로 각 모델을 차례대로 실행합니다.")
            parsed = PDFRepository(database).parsed(benchmark_paper) if benchmark_scope == "full_text" else True
            if benchmark_scope == "full_text" and not parsed:
                st.warning("PDF 원문 벤치마크를 위해 먼저 공개 PDF를 다운로드하고 파싱하세요.")
            if not installed_models:
                st.info("모델을 조회하려면 ‘설치된 Ollama 모델 확인’을 누르세요. 자동 다운로드하지 않습니다.")
            if st.button("선택 모델 벤치마크 작업 등록", key="quality_run_benchmark",
                         disabled=not selected_models or not installed_models or not parsed):
                try:
                    queue = JobQueue(database.path)
                    try:
                        job_id, created = queue.enqueue("benchmark",
                            {"paper_id": benchmark_paper, "scope": benchmark_scope, "models": selected_models},
                            [{"item_key": model, "paper_id": benchmark_paper, "scope": benchmark_scope, "model": model}
                             for model in selected_models])
                    finally:
                        queue.close()
                    start_worker(database.path, _queued_job_handler(database.path, config_path))
                    st.session_state["quality_benchmark_job"] = job_id
                    st.success(f"벤치마크 작업 {'등록 완료' if created else '이미 대기 중'} · {job_id[:8]} · 작업 관리에서 모델별 진행 상태 확인")
                except (OSError, ValueError, sqlite3.Error) as exc:
                    st.error(f"벤치마크를 등록할 수 없습니다: {exc}\n확인: SQLite 쓰기 권한과 선택 모델을 확인하세요.")

            with JobQueue(database.path) as queue:
                benchmark_jobs = [row for row in queue.list_jobs(100) if row["job_type"] == "benchmark"]
            if benchmark_jobs:
                job_ids = [row["job_id"] for row in benchmark_jobs]
                default_job = st.session_state.get("quality_benchmark_job")
                selected_job = st.selectbox("저장된 벤치마크 결과", job_ids,
                    index=job_ids.index(default_job) if default_job in job_ids else 0,
                    format_func=lambda value: next(f"{row['created_at']} · {row['status']} · {row['job_id'][:8]}" for row in benchmark_jobs if row["job_id"] == value),
                    key="quality_benchmark_result_job")
                result_path = _benchmark_job_output(config, selected_job)
                st.caption(f"JSONL 저장 위치: {result_path}")
                if result_path.is_file():
                    records = [json.loads(line) for line in result_path.read_text(encoding="utf-8").splitlines() if line.strip()]
                    st.dataframe([{"논문": paper_by_id.get(row.get("paper_id"), {}).get("title", row.get("paper_id")),
                        "모델": row.get("model"), "상태": row.get("status"), "초": row.get("metrics", {}).get("total_time_seconds"),
                        "입력 토큰": row.get("metrics", {}).get("input_tokens"), "출력 토큰": row.get("metrics", {}).get("output_tokens"),
                        "토큰/초": row.get("metrics", {}).get("generated_tokens_per_second"),
                        "메모리(bytes)": row.get("metrics", {}).get("model_memory_bytes"), "오류": row.get("error")}
                        for row in records], hide_index=True, width="stretch")
                    for row in records:
                        with st.expander(f"{row.get('model')} · 생성 요약 및 원문 근거"):
                            st.json(row.get("summary") or {})
                            if row.get("evidence"):
                                st.json(row["evidence"])
                    st.download_button("벤치마크 JSONL 다운로드", result_path.read_bytes(),
                        file_name=result_path.name, mime="application/x-ndjson", key=f"download_benchmark_{selected_job}")
                else:
                    st.info("벤치마크 결과가 아직 생성되지 않았습니다. 작업 관리에서 상태를 확인한 뒤 이 화면을 새로고침하세요.")

        with tabs[1]:
            st.subheader("골드셋 생성·수정")
            st.caption("AI 생성 후보는 참고 초안입니다. 직접 원문을 확인하고 ‘사람 확인’ 표시를 다시 해야 평가 골드로 인정됩니다.")
            paper_id = st.selectbox("골드셋 논문", paper_ids,
                format_func=lambda value: paper_by_id[value].get("title") or value, key="quality_gold_paper")
            scope_label = st.radio("골드셋 분석 범위", ["초록", "원문"], horizontal=True, key="quality_gold_scope")
            scope = "abstract" if scope_label == "초록" else "full_text"
            split = st.selectbox("데이터 분할", ["development", "evaluation"],
                format_func=lambda value: "개발용 (프롬프트 개선)" if value == "development" else "평가용 (최종 성능 측정)",
                key="quality_gold_split")
            topic_options = ["생존분석", "회귀분석", "역학", "수리통계학", "베이지안 통계학"]
            existing = next((row for row in quality.gold_sets() if row["paper_id"] == paper_id and row["scope"] == scope and row["split"] == split), None)
            topic_key = f"quality_topic_{paper_id}_{scope}_{split}"
            st.session_state.setdefault(topic_key, existing.get("topic_area") if existing and existing.get("topic_area") in topic_options else topic_options[0])
            topic_area = st.selectbox("초기 골드셋 분야", topic_options, key=topic_key)

            catalog = st.session_state.get("quality_model_catalog", {})
            installed_models = [model for model in config.available_models if model in catalog]
            candidate_model = st.selectbox("AI 후보 모델", installed_models, key="quality_candidate_model") if installed_models else None
            parsed = PDFRepository(database).parsed(paper_id) if scope == "full_text" else True
            if st.button("AI 정답 후보 생성 (검증되지 않은 초안)", key="quality_generate_candidate",
                         disabled=not candidate_model or not parsed):
                try:
                    job_id, created = _enqueue_analysis(database, paper_id, candidate_model, scope)
                    start_worker(database.path, _queued_job_handler(database.path, config_path))
                    st.success(f"AI 분석 후보 작업 {'등록' if created else '이미 대기 중'} · {job_id[:8]} · 완료 후 새로고침하세요.")
                except (DashboardError, OSError, ValueError, sqlite3.Error) as exc:
                    st.error(f"AI 후보 작업을 등록하지 못했습니다: {exc}")
            candidate_records = [row for row in database.analysis_results(paper_id)
                if row.get("status") == "completed" and row.get("model") == candidate_model
                and (row.get("analysis_scope", "").startswith("full_text") == (scope == "full_text"))] if candidate_model else []
            candidate = candidate_records[0] if candidate_records else None
            if candidate:
                st.warning(f"AI 생성 후보 · {candidate_model} · 검토 전이며 공식 평가 정답으로 사용되지 않습니다.")
                with st.expander("AI 후보 및 생성 근거 보기"):
                    st.json(candidate.get("analysis") or {})
                if st.button("AI 후보를 골드셋 편집란으로 복사 (미검증)", key="quality_copy_candidate"):
                    for field in QUALITY_FIELDS:
                        value = (candidate.get("analysis") or {}).get(field, "")
                        st.session_state[f"quality_gold_value_{paper_id}_{scope}_{split}_{field}"] = \
                            "\n".join(value) if isinstance(value, list) else str(value or "")
                        refs = [entry for entry in (candidate.get("analysis") or {}).get("evidence", []) if entry.get("field") == field]
                        st.session_state[f"quality_gold_ref_{paper_id}_{scope}_{split}_{field}"] = "\n".join(
                            f"{entry.get('section') or '섹션 미상'} · p.{entry.get('page_start') or '?'} · {entry.get('quote', '')}" for entry in refs)
                    st.session_state[f"quality_gold_verified_{paper_id}_{scope}_{split}"] = False
                    st.rerun()

            form_values: dict[str, str] = {}
            form_references: dict[str, str] = {}
            with st.form("quality_gold_form"):
                columns = st.columns(2)
                for index, field in enumerate(QUALITY_FIELDS):
                    value_key = f"quality_gold_value_{paper_id}_{scope}_{split}_{field}"
                    ref_key = f"quality_gold_ref_{paper_id}_{scope}_{split}_{field}"
                    if value_key not in st.session_state:
                        current = existing["gold"].get(field, "") if existing else ""
                        st.session_state[value_key] = "\n".join(current) if isinstance(current, list) else str(current or "")
                    if ref_key not in st.session_state:
                        st.session_state[ref_key] = (existing.get("field_references", {}).get(field, "") if existing else "")
                    with columns[index % 2]:
                        st.text_area(labels[field] + (" (한 줄에 항목 하나씩)" if field in LIST_FIELDS else ""), key=value_key, height=90)
                        st.text_area(f"{labels[field]} 원문 근거 (페이지/섹션/인용)", key=ref_key, height=60)
                    form_values[field] = value_key
                    form_references[field] = ref_key
                annotator = st.text_input("검토자", value=existing.get("annotator", "") if existing else "")
                source_reference = st.text_input("논문 식별/전체 참고 정보 (DOI 등)", value=existing.get("source_reference", "") if existing else "")
                # 새 버전마다 별도 위젯 키를 사용해 이전 버전의 확인 체크가 이어지지 않도록 합니다.
                current_version = existing.get("version", 0) if existing else 0
                verified_key = f"quality_gold_verified_{paper_id}_{scope}_{split}_v{current_version + 1}"
                st.session_state.setdefault(verified_key, False)
                verified = st.checkbox("입력한 필드와 근거를 원문과 대조해 이번 버전에서 직접 확인함", key=verified_key)
                if st.form_submit_button("골드셋 버전 저장"):
                    gold = {}
                    for field, key in form_values.items():
                        raw = st.session_state.get(key, "").strip()
                        if raw:
                            gold[field] = [line.strip() for line in raw.splitlines() if line.strip()] if field in LIST_FIELDS else raw
                    refs = {field: st.session_state.get(key, "").strip() for field, key in form_references.items()
                            if st.session_state.get(key, "").strip()}
                    try:
                        quality.save_gold(paper_id, gold, scope, split, annotator, source_reference, verified,
                                          topic_area=topic_area, field_references=refs)
                        st.success("골드셋 버전을 저장했습니다. 검토를 해제하면 공식 점수 대상에서 제외됩니다.")
                        st.rerun()
                    except ValueError as exc:
                        st.error(f"골드셋을 저장하지 못했습니다: {exc}")
            if existing:
                history = quality.gold_revisions(existing["gold_id"])
                with st.expander(f"버전 이력 ({len(history)}개)"):
                    versions = [row["version"] for row in history]
                    version = st.selectbox("골드셋 버전", versions, format_func=lambda value: f"v{value}", key=f"gold_revision_{existing['gold_id']}")
                    revision = next(row for row in history if row["version"] == version)
                    st.caption(f"저장 {revision['updated_at']} · 사람 확인 {bool(revision['verified'])} · 분야 {revision.get('topic_area') or '미지정'}")
                    st.json(revision["gold"])
                    st.json(revision.get("field_references", {}))
                    if st.button("이전 버전을 현재 편집란으로 복사 (새 버전 저장 필요)", key=f"restore_gold_revision_{existing['gold_id']}_{version}"):
                        for field in QUALITY_FIELDS:
                            value = revision["gold"].get(field, "")
                            st.session_state[f"quality_gold_value_{paper_id}_{scope}_{split}_{field}"] = \
                                "\n".join(value) if isinstance(value, list) else str(value or "")
                            st.session_state[f"quality_gold_ref_{paper_id}_{scope}_{split}_{field}"] = revision.get("field_references", {}).get(field, "")
                        st.session_state[verified_key] = False
                        st.rerun()
            evaluation_gold = quality.gold_sets("evaluation")
            domains = {name: sum(row.get("topic_area") == name and row.get("verified") and any(
                bool(value) for value in row["gold"].values()) for row in evaluation_gold) for name in topic_options}
            st.subheader("초기 평가 골드셋 분야 현황")
            st.dataframe([{"분야": name, "검토 완료": domains[name], "상태": "준비됨" if domains[name] else "미선정"}
                          for name in topic_options], hide_index=True, width="stretch")

        with tabs[2]:
            verified_gold = [row for row in quality.gold_sets("evaluation") if row["verified"]
                             and any(bool(value) for value in row["gold"].values())]
            if not verified_gold:
                st.warning("평가 불가: 원문과 대조해 검증 완료한 evaluation 골드셋이 없습니다. 점수는 생성하지 않았습니다.")
            else:
                st.caption(f"공식 평가에 포함될 검증 골드셋: {len(verified_gold)}개 · development 및 미검증 버전 제외")
            source_mode = st.radio("평가 입력 데이터", ["SQLite 완료 분석", "저장된 벤치마크 JSONL"], horizontal=True, key="quality_eval_source_mode")
            benchmark_path = ""
            if source_mode == "저장된 벤치마크 JSONL":
                with JobQueue(database.path) as queue:
                    benchmark_jobs = [row for row in queue.list_jobs(100) if row["job_type"] == "benchmark"]
                source_options = ["기존 benchmark JSONL 파일"] + [row["job_id"] for row in benchmark_jobs]
                selected_source = st.selectbox("벤치마크 파일 출처", source_options,
                    format_func=lambda value: value if value == "기존 benchmark JSONL 파일" else next(
                        f"{row['created_at']} · {row['status']} · {row['job_id'][:8]}" for row in benchmark_jobs if row["job_id"] == value),
                    key="quality_eval_benchmark_source")
                default_path = "reports/model_benchmark.jsonl" if selected_source == "기존 benchmark JSONL 파일" else str(_benchmark_job_output(config, selected_source))
                benchmark_path = st.text_input("모델 벤치마크 JSONL 경로", value=default_path, key="quality_eval_benchmark_path")
            can_evaluate = bool(verified_gold) and (source_mode == "SQLite 완료 분석" or (benchmark_path and Path(benchmark_path).is_file()))
            if st.button("검증된 골드셋으로 정확도 평가", key="run_quality_evaluation", disabled=not can_evaluate):
                try:
                    if source_mode == "저장된 벤치마크 JSONL":
                        analyses = load_benchmark_jsonl(benchmark_path, database)
                        analysis_source = str(Path(benchmark_path))
                    else:
                        analyses = database.completed_results()
                        analysis_source = "SQLite completed analyses"
                    quality_options = st.session_state.get("_project_settings", {}).get("quality_evaluation", {})
                    run_id, evaluated = run_evaluation(quality, analyses, split="evaluation",
                        aliases=quality_options.get("aliases", {}), settings={
                            "models": sorted({str(row.get("analysis_metadata", {}).get("model", row.get("model", ""))) for row in analyses}),
                            "scope": "matched_paper_scope", "comparison": "paired_by_paper_id_and_scope",
                            "analysis_source": analysis_source, "prompt_version_current": PROMPT_VERSION,
                            "generation_settings_current": {"context_length": config.context_length,
                                "temperature": config.temperature, "max_output_tokens": config.max_output_tokens,
                                "timeout_seconds": config.timeout_seconds},
                            "parser_version_current": st.session_state.get("_pdf_settings", {}).get("parser", "pymupdf"),
                            "aliases": quality_options.get("aliases", {}),
                        })
                    quality_run = quality.items(run_id)
                    csv_path, md_path = export_evaluation(quality_run, "reports", run_id)
                    st.session_state["quality_latest_run"] = run_id
                    st.session_state["quality_latest_exports"] = [str(csv_path), str(md_path)]
                    st.success(f"평가 저장 완료: {len(evaluated)}개 논문·모델 결과 · 평가 불가 항목은 점수에서 제외")
                    st.rerun()
                except (OSError, ValueError, sqlite3.Error) as exc:
                    st.error(f"정확도 평가 실패: {exc}\n확인: 검증 골드셋과 DOI/제목 연결된 완료 결과가 있는지 확인하세요.")

            latest_run = st.session_state.get("quality_latest_run")
            if latest_run:
                items = quality.items(latest_run)
                if items:
                    st.subheader("동일 논문 대응 비교")
                    pair_rows = []
                    for item in items:
                        metric = item["metrics"]["aggregate"]
                        pair_rows.append({"논문": paper_by_id.get(item["paper_id"], {}).get("title", item["paper_id"]),
                            "범위": item["analysis_scope"], "모델": item["model"], "Precision": metric.get("precision"),
                            "Recall": metric.get("recall"), "F1": metric.get("f1"),
                            "환각률 (문자열 proxy)": metric.get("hallucination_rate_lexical_proxy"),
                            "JSON 유효": item["metrics"].get("json_valid"),
                            "초": item["metadata"].get("total_time_seconds"),
                            "토큰/초": item["metadata"].get("generated_tokens_per_second"),
                            "메모리(bytes)": item["metadata"].get("model_memory_bytes")})
                    st.dataframe(pair_rows, hide_index=True, width="stretch")
                    st.subheader("모델별 공통 논문 평균")
                    st.dataframe(aggregate_by_model(items), hide_index=True, width="stretch")
                    st.caption("환각률과 P/R/F1은 정규화 문자열·숫자 기준 자동 proxy입니다. 의미 정확성은 아래 사람 판정으로 따로 기록합니다.")
                    exports = st.session_state.get("quality_latest_exports", [])
                    cols = st.columns(2)
                    for col, filepath, mime in zip(cols, exports, ("text/csv", "text/markdown")):
                        path = Path(filepath)
                        if path.is_file():
                            col.download_button(f"{path.suffix[1:].upper()} 다운로드", path.read_bytes(),
                                file_name=path.name, mime=mime, key=f"quality_download_{path.name}")
                    item_ids = [item["item_id"] for item in items]
                    item_id = st.selectbox("사람이 의미를 검토할 결과", item_ids,
                        format_func=lambda key: next(f"{item['model']} · {paper_by_id.get(item['paper_id'], {}).get('title', item['paper_id'])}" for item in items if item["item_id"] == key),
                        key="quality_human_item")
                    chosen = next(item for item in items if item["item_id"] == item_id)
                    field = st.selectbox("검토할 필드", QUALITY_FIELDS, format_func=lambda key: labels[key], key="quality_human_field")
                    gold_record = next((row for row in verified_gold if row["paper_id"] == chosen["paper_id"] and row["scope"] == chosen["analysis_scope"]), None)
                    detail_cols = st.columns(2)
                    with detail_cols[0]:
                        st.markdown("**사람이 확인한 정답**")
                        st.text(gold_record["gold"].get(field, "평가 항목 없음") if gold_record else "검증된 골드 항목 없음")
                        if gold_record:
                            st.caption(gold_record.get("field_references", {}).get(field, "필드 근거 미입력"))
                    with detail_cols[1]:
                        st.markdown("**모델 출력**")
                        st.text(chosen["prediction"].get(field, "확인 불가"))
                        st.caption(f"인용 문자열 검사: {chosen['metrics']['citation_string_match']['status']} · 의미 판정은 사람 평가에서만 기록")
                        for entry in [entry for entry in chosen["prediction"].get("evidence", []) if entry.get("field") == field]:
                            location = f"p. {entry['page_start']}" if entry.get("page_start") is not None else (entry.get("section") or "원문 위치 정보 없음")
                            st.caption(f"인용 근거 · {location}")
                            st.text(entry.get("quote", ""))
                    field_metrics = chosen["metrics"]["fields"].get(field, {})
                    if field_metrics.get("numeric_metrics"):
                        st.caption(f"수치 추출 비교 (자동 proxy): {field_metrics['numeric_metrics']}")
                    verdict = st.selectbox("의미적 근거 판정", ["supported", "partially_supported", "unsupported", "not_applicable"],
                        format_func=lambda value: {"supported":"근거가 주장을 뒷받침", "partially_supported":"일부만 뒷받침", "unsupported":"뒷받침하지 않음/오류", "not_applicable":"판정 제외"}[value], key="quality_human_verdict")
                    reviewer = st.text_input("사람 검토자", key="quality_reviewer")
                    note = st.text_input("오류 유형 또는 메모", key="quality_error_note")
                    error_type = st.selectbox("오류 분류", ["", "unsupported_claim", "omission", "numeric_error", "formula_error", "method_misclassification", "assumption_misclassification", "metric_misclassification", "citation_semantic_error", "translation_or_paraphrase", "other"],
                        format_func=lambda value: {"":"선택 안 함", "unsupported_claim":"근거 없는 주장/환각", "omission":"정답 누락", "numeric_error":"수치 오류", "formula_error":"수식 오류", "method_misclassification":"통계 모형·방법 분류 오류", "assumption_misclassification":"가정 분류 오류", "metric_misclassification":"평가 지표 분류 오류", "citation_semantic_error":"인용은 일치하나 의미가 맞지 않음", "translation_or_paraphrase":"번역·바꿔쓰기 오류", "other":"기타"}[value], key="quality_error_type")
                    if st.button("사람 판정 저장", key="save_quality_human_judgment"):
                        quality.set_human_judgment(item_id, field, verdict, reviewer, note, error_type)
                        st.success("사람의 의미 평가를 자동 점수와 분리해 저장했습니다.")
                        st.rerun()
                    judgments = [judgment for item in items for judgment in item["human_judgments"]]
                    if judgments:
                        counts = {}
                        for judgment in judgments:
                            key = judgment.get("error_type") or judgment["verdict"]
                            counts[key] = counts.get(key, 0) + 1
                        st.write("사람 검토 오류 유형 빈도", counts)


def _render_search_history(database: AnalysisStore, export_path: Path) -> None:
    """최근 검색 이력을 조건·상태와 함께 보여줍니다."""

    with st.expander("최근 검색 이력"):
        history = database.search_history(limit=20)
        if not history:
            st.caption("아직 기록된 검색이 없습니다.")
            return
        st.dataframe(
            [
                {
                    "실행 시각": item.get("started_at"),
                    "출처": item.get("source"),
                    "상태": item.get("status"),
                    "결과 수": item.get("result_count"),
                    "검색 상태": item.get("status"),
                    "CSV 상태": item.get("export_status"),
                    "검색어": ", ".join(item.get("query", {}).get("keywords", [])),
                }
                for item in history
            ],
            hide_index=True,
            width="stretch",
        )
        failed = [item for item in history if item.get("status") == "completed" and item.get("export_status") == "failed"]
        if failed:
            selected_run_id = st.selectbox("CSV를 다시 만들 검색", options=[item["search_run_id"] for item in failed],
                format_func=lambda run_id: f"{next(item['started_at'] for item in failed if item['search_run_id'] == run_id)} · {run_id[:8]}",
                key="retry_export_run")
            if st.button("SQLite 결과에서 CSV 재생성", key="retry_export_button"):
                try:
                    count = retry_search_export(database, selected_run_id, export_path)
                    st.success(f"DB에서 {count}편을 다시 내보냈습니다.")
                    st.rerun()
                except DashboardError as exc:
                    st.error(f"CSV 재생성 실패: {exc}")


def _all_papers(database: AnalysisStore) -> list[dict[str, Any]]:
    """선택 메뉴에서 사용할 최근 DB 논문 목록을 가져옵니다."""
    return database.list_papers(limit=1000)


def _paper_picker(database: AnalysisStore, label: str, key: str) -> dict[str, Any] | None:
    """메뉴 간 지속되는 논문 ID를 사용해 상세·분석 대상 논문을 선택합니다."""
    papers = _all_papers(database)
    if not papers:
        st.info("저장된 논문이 없습니다. ‘논문 검색’ 메뉴에서 먼저 검색하세요.")
        return None
    by_id = {paper["paper_id"]: paper for paper in papers}
    active = st.session_state.get("active_paper_id")
    if active not in by_id:
        active = papers[0]["paper_id"]
        st.session_state["active_paper_id"] = active
    selected_id = st.selectbox(label, list(by_id), index=list(by_id).index(active),
        format_func=lambda value: _paper_label(by_id[value]), key=key)
    st.session_state["active_paper_id"] = selected_id
    return by_id[selected_id]


def _latest_search_id(database: AnalysisStore) -> str | None:
    """세션에 남은 검색 ID가 없으면 DB의 가장 최근 검색을 사용합니다."""
    run_id = st.session_state.get("latest_search_run_id")
    if run_id and database.get_search(run_id):
        return run_id
    history = database.search_history(limit=1)
    return history[0]["search_run_id"] if history else None


def _render_dashboard_page(database: AnalysisStore) -> None:
    """실제 SQLite 건수와 최근 DB 레코드만 대시보드에 표시합니다."""
    st.header("대시보드")
    total = database.count_papers()
    favorites = database.count_papers(favorite=True)
    unread = database.count_papers(read=False)
    history = database.search_history(limit=5)
    analysis_counts = database.connection.execute(
        "SELECT status,COUNT(*) AS n FROM paper_analyses GROUP BY status ORDER BY status"
    ).fetchall()
    cols = st.columns(4)
    cols[0].metric("저장 논문", total)
    cols[1].metric("즐겨찾기", favorites)
    cols[2].metric("읽지 않음", unread)
    cols[3].metric("최근 검색", len(history))
    st.subheader("최근 검색 기록")
    if history:
        st.dataframe([{"시각": row.get("started_at"), "출처": row.get("source"),
                       "상태": row.get("status"), "결과": row.get("result_count"),
                       "조건": ", ".join(row.get("query", {}).get("keywords", []))}
                      for row in history], hide_index=True, width="stretch")
    else:
        st.caption("검색 기록이 없습니다.")
    st.subheader("분석 상태 (SQLite)")
    if analysis_counts:
        st.dataframe([{"상태": row["status"], "분석 수": row["n"]} for row in analysis_counts],
                     hide_index=True, width="stretch")
    else:
        st.caption("저장된 분석이 없습니다.")
    recent = database.list_papers(limit=5)
    if recent:
        st.subheader("최근 저장 논문")
        st.dataframe([{"제목": p.get("title"), "출판일": p.get("publication_date"),
                       "관련성": p.get("relevance_score")} for p in recent], hide_index=True, width="stretch")
        chosen = st.selectbox("상세 보기 대상", [p["paper_id"] for p in recent],
            format_func=lambda value: _paper_label(next(p for p in recent if p["paper_id"] == value)),
            key="dashboard_recent_paper")
        st.session_state["active_paper_id"] = chosen
        st.button("보관함에서 열기", on_click=_route_to_paper, args=(chosen, "논문 보관함"), key="dashboard_open_paper")


def _render_search_page(database: AnalysisStore) -> None:
    """최근 검색 실행 결과에서 논문을 고르고 상세·분석 메뉴로 이동합니다."""
    st.header("논문 검색")
    st.caption("검색 조건은 왼쪽에서 바꾸세요. 출처별 검색 실패는 나머지 출처 결과와 함께 기록됩니다.")
    run_id = _latest_search_id(database)
    if not run_id:
        st.info("검색 기록이 없습니다. 왼쪽 조건을 입력하고 ‘논문 검색’을 누르세요.")
        return
    run = database.get_search(run_id)
    source_runs = database.source_history(run_id)
    if run:
        st.write(f"최근 검색 · {run.get('started_at')} · 상태 {run.get('status')} · {run.get('result_count')}편")
    if source_runs:
        st.dataframe([{"출처": row["source"], "키워드": row["keyword"], "상태": row["status"],
                       "결과": row["result_count"], "호출": row["api_calls"], "재시도": row["retries"],
                       "초": round(row["elapsed_seconds"], 2), "오류": row["error"]}
                      for row in source_runs], hide_index=True, width="stretch")
    results = database.search_results(run_id)
    if not results:
        st.warning("이 검색 실행에는 표시할 결과가 없습니다. 다른 검색을 실행하거나 검색 이력을 확인하세요.")
        return
    st.dataframe([{"제목": row.get("title"), "저자": row.get("authors"),
                   "출판일": row.get("publication_date"), "출처": ", ".join(row.get("sources", [])),
                   "관련성": row.get("relevance_score")} for row in results], hide_index=True, width="stretch")
    ids = [row["paper_id"] for row in results]
    active = st.session_state.get("active_paper_id")
    index = ids.index(active) if active in ids else 0
    selected = st.selectbox("검색 결과 논문", ids, index=index,
        format_func=lambda value: _paper_label(next(row for row in results if row["paper_id"] == value)),
        key="search_result_paper")
    st.session_state["active_paper_id"] = selected
    actions = st.columns(2)
    actions[0].button("논문 보관함에서 상세 보기", on_click=_route_to_paper,
                      args=(selected, "논문 보관함"), key="search_open_library")
    actions[1].button("AI 분석으로 이동", on_click=_route_to_paper,
                      args=(selected, "AI 분석"), key="search_open_analysis")


def _render_analysis_page(database: AnalysisStore, config: Any, model: str, pdf_settings: dict[str, Any]) -> None:
    """선택 논문의 초록/파싱 원문 분석을 기존 service 계층으로 실행합니다."""
    st.header("AI 분석")
    paper = _paper_picker(database, "분석 대상 논문", "analysis_paper_picker")
    if not paper:
        return
    st.subheader(paper.get("title") or "제목 없음")
    st.caption(f"선택 모델: {model} · 분석은 로컬 Ollama에서 순차 실행됩니다.")
    st.text(paper.get("abstract") or "초록이 저장되어 있지 않습니다.")
    repository = PDFRepository(database)
    parsed = repository.parsed(paper["paper_id"])
    scope_label = st.radio("분석 입력 범위", ["초록", "PDF 원문"], horizontal=True,
        key=f"analysis_menu_scope_{paper['paper_id']}")
    scope = "full_text" if scope_label == "PDF 원문" else "abstract"
    mode_labels = {"빠른 분석": "quick", "표준 분석": "standard", "심층 분석": "deep"}
    mode_label = st.selectbox("분석 모드", list(mode_labels),
        index=list(mode_labels.values()).index(config.analysis_mode),
        key=f"analysis_menu_mode_{paper['paper_id']}",
        help="빠른 분석은 초록만, 표준 분석은 초록·서론·방법·결과·결론 중심, 심층 분석은 전체 본문을 처리합니다.")
    analysis_mode = mode_labels[mode_label]
    if analysis_mode == "quick":
        scope = "abstract"
        st.caption("빠른 분석은 초록만 사용합니다. PDF 원문을 선택해도 입력 범위는 초록으로 전환됩니다.")
    if scope == "full_text" and not parsed:
        st.warning("원문 분석 전에 PDF를 확보·파싱해야 합니다. ‘논문 보관함’ 메뉴에서 공개 PDF 다운로드 또는 파일 업로드를 진행하세요.")
        st.button("보관함에서 PDF 열기", on_click=_route_to_paper,
                  args=(paper["paper_id"], "논문 보관함"), key=f"analysis_open_pdf_{paper['paper_id']}")
    elif st.button("선택 논문 분석을 작업 대기열에 추가", type="primary", key=f"analysis_run_{paper['paper_id']}_{scope}_{analysis_mode}"):
        try:
            job_id, created = _enqueue_analysis(database, paper["paper_id"], model, scope, analysis_mode)
            start_worker(database.path, _queued_job_handler(database.path, Path(os.environ.get("STATRESEARCH_CONFIG", "config.yaml"))))
            st.success(f"분석 작업 {'대기열에 추가' if created else '이미 대기 중'} · {job_id[:8]} · 현재 모델 {model}")
        except (DashboardError, DatabaseError, OSError, ValueError, sqlite3.Error) as exc:
            st.error(f"분석 작업을 등록하지 못했습니다: {exc}\n확인: 논문, 분석 범위 및 SQLite 쓰기 권한을 확인하세요.")
    rows = [row for row in database.analysis_results(paper["paper_id"])
            if row["status"] == "completed" and (row["analysis_scope"].startswith("full_text") == (scope == "full_text"))]
    if rows:
        record = rows[0]
        st.warning("AI 생성 초안 · 결과를 연구에 인용하기 전에 원문과 대조해 검토하세요.")
        st.caption(f"{record['model']} · {record['analysis_scope']} · 모드 {record.get('analysis_mode', 'legacy')} · {record['updated_at']}")
        if record.get("omitted_sections"):
            st.info("표준 분석에서 생략한 섹션: " + ", ".join(record["omitted_sections"]))
        _display_analysis(record.get("analysis") or {})
    elif scope == "abstract":
        st.info("이 범위의 완료 분석이 없습니다. 분석 실행 버튼으로 시작하세요.")


def _render_review_page(database: AnalysisStore) -> None:
    """분석 초안과 페이지 근거를 보며 검토 상태를 저장합니다."""
    st.header("분석 검토")
    paper = _paper_picker(database, "검토할 논문", "review_paper_picker")
    if not paper:
        return
    records = [row for row in database.analysis_results(paper["paper_id"]) if row["status"] == "completed"]
    if not records:
        st.info("완료된 분석이 없습니다. ‘AI 분석’ 메뉴에서 먼저 실행하세요.")
        st.button("AI 분석으로 이동", on_click=_route_to_paper,
                  args=(paper["paper_id"], "AI 분석"), key=f"review_to_analysis_{paper['paper_id']}")
        return
    labels = {"unreviewed": "미검토", "reviewed": "검토 완료", "revision_required": "수정 필요"}
    index = st.selectbox("분석 기록", range(len(records)),
        format_func=lambda i: f"{records[i]['analysis_scope']} · {records[i]['model']} · {records[i]['updated_at']}",
        key=f"review_record_{paper['paper_id']}")
    record = records[index]
    st.warning("AI 생성 초안 · 인용 문자열 일치와 의미상 근거 정확성은 별도로 확인하세요.")
    st.caption(f"현재 상태: {labels.get(record.get('review_status'), '미검토')}")
    _display_analysis(record.get("analysis") or {})
    review_cols = st.columns(3)
    for col, status, label in zip(review_cols, ("unreviewed", "reviewed", "revision_required"),
                                  ("미검토", "검토 완료", "수정 필요")):
        if col.button(label, key=f"review_menu_{status}_{record['cache_key']}"):
            database.set_review_status(record["cache_key"], status)
            st.rerun()
    if record.get("analysis_scope", "").startswith("full_text"):
        parsed = PDFRepository(database).parsed(paper["paper_id"])
        pages = parsed.get("pages", []) if parsed else []
        if pages:
            page_numbers = [item["page_number"] for item in pages]
            evidence_pages = sorted({p for item in record.get("analysis", {}).get("evidence", [])
                                     for p in (item.get("page_start"), item.get("page_end")) if p in page_numbers})
            choices = evidence_pages or page_numbers
            page_number = st.selectbox("원문 근거 페이지", choices, key=f"review_page_{paper['paper_id']}")
            page = next(item for item in pages if item["page_number"] == page_number)
            left, right = st.columns(2)
            with left:
                st.markdown(f"**원문 · p. {page_number}**")
                for block in page.get("blocks", []):
                    if block.get("text") and not block.get("removed_margin"):
                        st.text(block["text"])
            with right:
                st.markdown("**이 페이지의 분석 근거**")
                matches = [item for item in record.get("analysis", {}).get("evidence", [])
                           if item.get("page_start") is not None and item["page_start"] <= page_number <= (item.get("page_end") or item["page_start"])]
                if not matches:
                    st.caption("이 페이지를 가리키는 근거가 없습니다.")
                for item in matches:
                    st.caption(f"{FIELD_LABELS.get(item.get('field'), item.get('field'))} · {item.get('section') or '섹션 미상'}")
                    st.text(item.get("quote", ""))


def _render_jobs_page(database: AnalysisStore) -> None:
    """영속 작업 진행/복구, 시스템 상태 및 실행 로그를 보여줍니다."""
    st.header("작업 관리")
    tabs = st.tabs(["작업 대기열", "시스템 상태", "통합 실행 로그"])
    with JobQueue(database.path) as queue:
        with tabs[0]:
            st.caption("단일 worker가 검색 또는 논문 분석을 한 번에 하나씩 처리합니다. 취소는 현재 논문/검색 호출을 마친 뒤 안전한 경계에서 반영됩니다.")
            if st.button("상태 새로고침", key="jobs_refresh"):
                st.rerun()
            jobs = queue.list_jobs(limit=50)
            if not jobs:
                st.info("등록된 작업이 없습니다. 논문 검색 또는 AI 분석 화면에서 작업을 등록하세요.")
            papers = {item["paper_id"]: item for item in database.list_papers(limit=1000)}
            for job in jobs:
                state_label = "취소 요청됨 · 현재 안전 경계까지 처리 중" if job["cancel_requested"] and job["status"] == "running" else job["status"]
                with st.expander(f"{job['job_type']} · {state_label} · {job['job_id'][:8]}", expanded=job["status"] in {"pending", "running", "failed"}):
                    total = max(1, job["total_items"])
                    finished = job["completed_items"] + job["failed_items"] + job["cancelled_items"]
                    st.progress(min(1.0, finished / total), text=f"전체 {finished}/{job['total_items']} · 완료 {job['completed_items']} · 실패 {job['failed_items']} · 취소 {job['cancelled_items']}")
                    payload = job.get("payload", {})
                    current_model = payload.get("model") or (job.get("items") or [{}])[0].get("payload", {}).get("model")
                    st.caption(f"모델: {current_model or '해당 없음'} · 분석 모드: {payload.get('analysis_mode', '해당 없음')} · 생성: {job['created_at']} · 경과 기준 예상 잔여: " +
                               (f"약 {job['eta_seconds']:.0f}초" if job.get("eta_seconds") is not None else "측정 데이터 없음"))
                    recent_progress = [entry for entry in queue.logs(limit=500)
                                       if entry.get("job_id") == job["job_id"] and entry.get("event") == "analysis_progress"]
                    if recent_progress:
                        latest = recent_progress[0]
                        details = json.loads(latest.get("details_json") or "{}")
                        remaining = details.get("estimated_remaining_seconds")
                        cache_label = "캐시 재사용" if details.get("cache_hit") else "모델 호출"
                        st.info(f"현재 단계: {details.get('phase')} {details.get('processed')}/{details.get('total')} · "
                                f"{cache_label} · "
                                f"{details.get('section')} · 예상 잔여 {remaining:.0f}초" if remaining is not None else
                                f"현재 단계: {details.get('phase')} {details.get('processed')}/{details.get('total')} · {cache_label} · {details.get('section')}")
                    item_rows = []
                    for item in job["items"]:
                        item_payload = item["payload"]
                        paper_id = item_payload.get("paper_id")
                        item_rows.append({"논문/항목": papers.get(paper_id, {}).get("title", paper_id or item.get("item_key")),
                                          "상태": item["status"], "초": round(item["elapsed_seconds"], 1) if item.get("elapsed_seconds") is not None else None,
                                          "캐시 재사용": (item.get("result") or {}).get("cache_reused", False),
                                          "오류": item.get("error")})
                    st.dataframe(item_rows, hide_index=True, width="stretch")
                    if job["status"] in {"pending", "running"}:
                        if st.button("작업 취소 요청", key=f"cancel_{job['job_id']}"):
                            state = queue.request_cancel(job["job_id"])
                            st.info("작업을 대기열에서 취소했습니다." if state == "cancelled" else "취소 요청을 저장했습니다. 실행 중인 호출이 끝나면 안전한 경계에서 중단합니다.")
                            st.rerun()
                    if job["failed_items"]:
                        if st.button("실패한 논문만 재시도", key=f"retry_{job['job_id']}"):
                            retry_id, _ = queue.retry_failed(job["job_id"])
                            start_worker(database.path, _queued_job_handler(database.path, Path(os.environ.get("STATRESEARCH_CONFIG", "config.yaml"))))
                            st.success(f"실패 항목만 새 작업으로 재등록했습니다 · {retry_id[:8]}")
                            st.rerun()
        with tabs[1]:
            if st.button("시스템 상태 확인", key="system_health_check"):
                try:
                    health = inspect_system(database.path, load_summarizer_config(Path(os.environ.get("STATRESEARCH_CONFIG", "config.yaml"))).base_url)
                    st.session_state["system_health_result"] = health
                    queue.log("info", "health_check", "사용자가 시스템 상태 점검을 실행했습니다.", details={
                        "components": {key: value.get("status") for key, value in health.items() if isinstance(value, dict)}})
                except Exception as exc:
                    st.error(f"상태 확인 중 오류가 발생했습니다: {exc}\n확인: Ollama 주소와 네트워크 연결, SQLite 경로를 점검하세요.")
            health = st.session_state.get("system_health_result")
            if health:
                st.caption(f"마지막 확인: {health['checked_at']}")
                rows = [{"항목": key, "상태": value.get("status"), "상세": value.get("detail", ""),
                         "해결 방법": value.get("solution", ""), "응답 초": value.get("elapsed_seconds")}
                        for key, value in health.items() if isinstance(value, dict)]
                st.dataframe(rows, hide_index=True, width="stretch")
                if health.get("memory"):
                    st.metric("가용 메모리", f"{health['memory']['available_gb']:.2f} GB", f"사용 {health['memory']['used_percent']:.0f}%")
                if health.get("disk"):
                    st.metric("저장 공간", f"{health['disk']['free_gb']:.2f} GB 남음", f"사용 {health['disk']['used_percent']:.0f}%")
            else:
                st.info("상태 확인을 누르면 Ollama(로컬), SQLite, OpenAlex·PubMed·arXiv 및 시스템 자원을 점검합니다. 외부 API 확인은 각 공식 API에 작은 읽기 요청을 보냅니다.")
        with tabs[2]:
            logs = queue.logs(limit=300)
            level = st.selectbox("로그 수준", ["전체", "info", "warning", "error"], key="job_log_level")
            if level != "전체":
                logs = [row for row in logs if row["level"] == level]
            if logs:
                st.dataframe([{"시각": row["created_at"], "수준": row["level"], "이벤트": row["event"],
                               "작업": (row["job_id"] or "")[:8], "상세": row["message"], "메타데이터": row["details_json"]}
                              for row in logs], hide_index=True, width="stretch")
            else:
                st.caption("실행 로그가 없습니다.")


def _render_settings_page(path: Path, database: AnalysisStore, search_config: Any,
                          summarizer_config: Any, preferences: dict[str, Any]) -> None:
    """검색 기본값과 기본 모델을 별도 파일에 저장해 config.yaml을 덮어쓰지 않습니다."""
    st.header("환경 설정")
    st.caption("여기서 저장하는 값은 대시보드 기본값입니다. 프로젝트 원본 config.yaml은 수정하지 않습니다.")
    pref_path = _preferences_path(database)
    settings_defaults = {
        "settings_keywords": preferences.get("keywords", "\n".join(search_config.keywords)),
        "settings_date_from": date.fromisoformat(preferences.get("date_from", search_config.date_from.isoformat())),
        "settings_date_to": date.fromisoformat(preferences.get("date_to", search_config.date_to.isoformat())),
        "settings_max_results": int(preferences.get("max_results", search_config.max_results)),
        "settings_sources": preferences.get("sources", st.session_state.get("_search_options", {}).get("enabled_sources", ["openalex", "pubmed", "arxiv"])),
        "settings_default_model": preferences.get("default_model", summarizer_config.model),
    }
    for key, value in settings_defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value
    with st.form("dashboard_preferences_form"):
        keywords = st.text_area("기본 검색 키워드 (한 줄에 하나씩)", key="settings_keywords")
        start = st.date_input("기본 시작일", key="settings_date_from")
        end = st.date_input("기본 종료일", key="settings_date_to")
        max_results = st.number_input("기본 최대 논문 수", min_value=1, max_value=10_000,
            step=5, key="settings_max_results")
        sources = st.multiselect("기본 검색 출처", ["openalex", "pubmed", "arxiv"],
            key="settings_sources")
        default_model = st.selectbox("기본 요약 모델", summarizer_config.available_models, key="settings_default_model")
        submitted = st.form_submit_button("대시보드 기본값 저장", type="primary")
    if submitted:
        try:
            validated = make_search_config(search_config, keywords, start, end, int(max_results))
            if not sources:
                raise DashboardError("기본 검색 출처를 하나 이상 선택하세요.")
            saved = {"keywords": "\n".join(validated.keywords), "date_from": start.isoformat(),
                     "date_to": end.isoformat(), "max_results": int(max_results),
                     "sources": list(sources), "default_model": default_model}
            backup = _save_preferences(pref_path, saved)
            st.session_state["dashboard_preferences"] = saved
            st.session_state["search_context"] = {}
            st.session_state["_pending_default_model"] = default_model
            notice = f"대시보드 기본값을 저장했습니다: {pref_path}" + (f" · 이전 값 백업: {backup.name}" if backup else "")
            st.session_state["_settings_saved_message"] = notice
            st.rerun()
        except (DashboardError, OSError, ValueError) as exc:
            st.error(f"설정을 저장하지 못했습니다: {exc}\n확인: 키워드, 날짜 범위, 출처 선택과 저장 폴더 권한을 확인하세요.")
    st.subheader("연결 경로")
    st.write(f"설정 원본: `{path}`")
    st.write(f"SQLite: `{database.path}`")
    st.write(f"Ollama 주소: `{summarizer_config.base_url}` (로컬 주소만 허용)")
    st.caption("Ollama·학술 API·SQLite 연결과 시스템 자원은 ‘작업 관리 → 시스템 상태’에서 요청 시 확인합니다.")


def main() -> None:
    """대시보드 앱의 본문을 구성합니다."""

    st.set_page_config(page_title="StatResearch AI", page_icon="📚", layout="wide")
    st.markdown(
        """
        <style>
        .block-container { padding-top: 1.7rem; padding-bottom: 3rem; }
        [data-testid="stMetric"] { background: #f6f8fb; border: 1px solid #e7ebf1; padding: .75rem 1rem; border-radius: 12px; }
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.title("📚 StatResearch AI")
    st.caption("통계학 논문 검색 · 로컬 AI 요약 · 개인 읽기 목록")

    try:
        search_config, summarizer_config, config_path = _load_project_settings()
        database = AnalysisStore(summarizer_config.database_path)
    except (OpenAlexError, SummarizerError, DatabaseError, OSError) as exc:
        st.error(f"설정 또는 데이터베이스를 열 수 없습니다: {exc}")
        st.stop()

    try:
        try:
            _resume_worker_if_needed(database.path, config_path)
        except (sqlite3.Error, OSError) as exc:
            st.error(f"대기 작업을 복구하지 못했습니다: {exc}\n확인: SQLite 파일 권한과 디스크 여유 공간을 점검하세요. 작업 기록은 보존되어 있습니다.")
        preferences = _load_preferences(_preferences_path(database))
        st.session_state["dashboard_preferences"] = preferences
        pending_model = st.session_state.pop("_pending_default_model", None)
        if pending_model in summarizer_config.available_models:
            st.session_state["selected_model"] = pending_model
        menu, model = _render_sidebar(search_config, summarizer_config, database, config_path, preferences)
        saved_message = st.session_state.pop("_settings_saved_message", None)
        if saved_message:
            st.success(saved_message)
        pdf_settings = st.session_state.get("_pdf_settings", {})

        if menu == "대시보드":
            _render_dashboard_page(database)
            return
        if menu == "논문 검색":
            _render_search_page(database)
            return
        if menu == "AI 분석":
            _render_analysis_page(database, summarizer_config, model, pdf_settings)
            return
        if menu == "분석 검토":
            _render_review_page(database)
            return
        if menu == "모델 평가":
            st.header("모델 평가")
            _render_quality_evaluation(database, _all_papers(database), summarizer_config, config_path, expanded=True)
            return
        if menu == "작업 관리":
            _render_jobs_page(database)
            return
        if menu == "환경 설정":
            _render_settings_page(config_path, database, search_config, summarizer_config, preferences)
            return

        total_papers = database.count_papers()
        favorite_count = database.count_papers(favorite=True)
        unread_count = database.count_papers(read=False)

        metric_cols = st.columns(3)
        metric_cols[0].metric("저장 논문", total_papers)
        metric_cols[1].metric("즐겨찾기", favorite_count)
        metric_cols[2].metric("읽지 않음", unread_count)

        st.header("논문 보관함")
        list_controls = st.columns([2, 1, 1])
        list_filter = list_controls[0].radio(
            "목록 보기", ("전체", "즐겨찾기", "읽지 않음"), horizontal=True, label_visibility="collapsed"
        )
        filter_kwargs = {"favorite": True} if list_filter == "즐겨찾기" else ({"read": False} if list_filter == "읽지 않음" else {})
        filter_cols = st.columns([1, 1, 1, 2])
        source_filter = filter_cols[0].selectbox("출처 필터", ["전체", "openalex", "pubmed", "arxiv"])
        type_options = {"전체": None, "방법론 연구": "methodology", "이론 연구": "theory", "응용 연구": "applied", "리뷰": "review", "계산 연구": "computational"}
        type_filter = filter_cols[1].selectbox("논문 유형", list(type_options))
        minimum_default = float(st.session_state.get("_search_options", {}).get("relevance", {}).get("minimum_score", 0.0))
        min_score = filter_cols[2].slider("최소 관련성 점수", 0.0, 1.0, minimum_default, 0.05)
        title_query = filter_cols[3].text_input("제목 또는 초록 검색", key="paper_text_filter")
        sort_cols = st.columns([2, 1])
        sort_options = {"최근 갱신": "updated_at", "출판일": "publication_date",
                        "관련성 점수": "relevance_score", "제목": "title"}
        sort_by = sort_cols[0].selectbox("정렬 기준", list(sort_options))
        sort_direction = sort_cols[1].selectbox("정렬 순서", ["내림차순", "오름차순"])
        if source_filter != "전체": filter_kwargs["source"] = source_filter
        if type_options[type_filter]: filter_kwargs["paper_type"] = type_options[type_filter]
        if min_score > 0: filter_kwargs["min_relevance"] = min_score
        if title_query.strip(): filter_kwargs["title_query"] = title_query.strip()
        filtered_count = database.count_papers(**filter_kwargs)
        page_size = 25
        page_count = max(1, (filtered_count + page_size - 1) // page_size)
        page_key = f"paper_page_{list_filter}"
        if st.session_state.get(page_key, 1) > page_count:
            st.session_state[page_key] = page_count
        page_number = list_controls[2].selectbox("페이지", options=range(1, page_count + 1), key=page_key)
        papers = database.list_papers(
            **filter_kwargs,
            sort_by=sort_options[sort_by],
            descending=sort_direction == "내림차순",
            limit=page_size,
            offset=(page_number - 1) * page_size,
        )
        list_controls[1].caption(f"표시 {len(papers)}편")

        if papers:
            st.caption("관련성 점수는 선택한 주제와의 관련도를 나타내며 논문의 절대적 학술 품질을 뜻하지 않습니다.")
            st.dataframe(
                [
                    {
                        "제목": paper.get("title"),
                        "저자": paper.get("authors"),
                        "출판일": paper.get("publication_date"),
                        "학술지": paper.get("journal"),
                        "관련성": paper.get("relevance_score"),
                        "즐겨찾기": "★" if paper.get("is_favorite") else "",
                        "읽음": "읽음" if paper.get("is_read") else "읽지 않음",
                    }
                    for paper in papers
                ],
                hide_index=True,
                width="stretch",
            )
            visible_paper_ids = [paper["paper_id"] for paper in papers]
            if st.session_state.get("selected_paper_id") not in visible_paper_ids:
                active = st.session_state.get("active_paper_id")
                st.session_state["selected_paper_id"] = active if active in visible_paper_ids else visible_paper_ids[0]
            selected_id = st.selectbox(
                "상세 정보를 볼 논문",
                options=visible_paper_ids,
                format_func=lambda paper_id: _paper_label(next(p for p in papers if p["paper_id"] == paper_id)),
                key="selected_paper_id",
            )
            st.session_state["active_paper_id"] = selected_id
            selected_paper = next(paper for paper in papers if paper["paper_id"] == selected_id)
            nav_cols = st.columns(2)
            nav_cols[0].button("AI 분석 열기", on_click=_route_to_paper,
                args=(selected_id, "AI 분석"), key=f"library_to_analysis_{selected_id}")
            nav_cols[1].button("분석 검토 열기", on_click=_route_to_paper,
                args=(selected_id, "분석 검토"), key=f"library_to_review_{selected_id}")

            source_records = database.paper_sources(selected_id)
            if source_records:
                st.caption("검색 출처: " + ", ".join(dict.fromkeys(row["source"] for row in source_records)))
                with st.expander("출처별 메타데이터"):
                    for source_record in source_records:
                        st.write(source_record["source"], source_record["external_id"] or "외부 ID 없음")
                        st.json(source_record["metadata"])
            relevance_record = database.latest_relevance_assessment(selected_id)
            if relevance_record:
                criterion_labels = {
                    "topic_relevance": "연구 주제 관련성", "statistical_method_relevance": "통계 방법론 관련성",
                    "theoretical_contribution": "이론적 기여", "recency": "최신성", "reproducibility": "재현 가능성",
                }
                with st.expander("관련성 평가 근거"):
                    st.caption("주제별 탐색 점수이며 절대적 논문 품질 평가가 아닙니다. AI 평가 초안입니다.")
                    st.write(f"모델: {relevance_record['model']} · 상태: {relevance_record['status']} · 근거 범위: {relevance_record['coverage']:.0%}")
                    for criterion in relevance_record["assessment"].get("criteria", []):
                        score_text = f"{criterion['score']:.2f}" if criterion.get("score") is not None else "확인 불가"
                        st.markdown(f"**{criterion_labels.get(criterion['criterion'], criterion['criterion'])}: {score_text}**")
                        st.text(criterion.get("rationale", ""))
                        for evidence in criterion.get("evidence", []):
                            st.caption(f"원문/메타데이터 근거: {evidence}")
                    types = relevance_record["assessment"].get("paper_types", [])
                    st.write("논문 유형: " + (", ".join(item["type"] for item in types) if types else "확인 불가"))
            active_query = st.session_state.get("relevance_query", ", ".join(search_config.keywords))
            label_hash = hashlib.sha256(active_query.strip().casefold().encode()).hexdigest()
            label_cols = st.columns(3)
            label_cols[0].caption("관련성 평가 기준 라벨")
            if label_cols[1].button("이 주제와 관련 있음", key=f"label_yes_{selected_id}"):
                database.set_relevance_label(selected_id, label_hash, True)
                st.success("사용자 판단을 저장했습니다.")
            if label_cols[2].button("관련 없음", key=f"label_no_{selected_id}"):
                database.set_relevance_label(selected_id, label_hash, False)
                st.success("사용자 판단을 저장했습니다.")

            with st.container(border=True):
                st.text(f"제목: {selected_paper.get('title') or '제목 없음'}")
                meta_cols = st.columns(4)
                meta_cols[0].text(f"저자 · {selected_paper.get('authors') or '확인 불가'}")
                meta_cols[1].text(f"출판일 · {selected_paper.get('publication_date') or '확인 불가'}")
                meta_cols[2].text(f"학술지 · {selected_paper.get('journal') or '확인 불가'}")
                meta_cols[3].text(f"DOI · {selected_paper.get('doi') or '없음'}")
                if selected_paper.get("landing_page_url"):
                    validated_url = _validated_paper_url(selected_paper["landing_page_url"])
                    if validated_url:
                        paper_url, domain = validated_url
                        st.caption(f"외부 도메인: {domain}")
                        st.link_button("논문 페이지 열기", paper_url)
                    else:
                        st.caption("논문 링크를 열 수 없습니다: http/https 주소를 확인할 수 없습니다.")

                action_cols = st.columns([1, 1, 2])
                if action_cols[0].button(
                    "★ 즐겨찾기 해제" if selected_paper.get("is_favorite") else "☆ 즐겨찾기 추가",
                    key=f"favorite_{selected_id}",
                ):
                    database.set_favorite(selected_id, not bool(selected_paper.get("is_favorite")))
                    st.rerun()
                if action_cols[1].button(
                    "읽지 않음으로 표시" if selected_paper.get("is_read") else "읽음으로 표시",
                    key=f"read_{selected_id}",
                ):
                    database.set_read(selected_id, not bool(selected_paper.get("is_read")))
                    st.rerun()
                action_cols[2].caption(
                    f"관련성 {selected_paper['relevance_score']:.2f} · {selected_paper.get('relevance_model')}"
                    if selected_paper.get("relevance_score") is not None
                    else "관련성 점수 미평가"
                )

                with st.expander("초록", expanded=True):
                    st.text(selected_paper.get("abstract") or "초록이 저장되어 있지 않습니다.")

                pdf_repo = PDFRepository(database)
                pdf_record = pdf_repo.latest(selected_id)
                st.subheader("PDF 원문")
                if pdf_record:
                    st.caption(f"상태: {pdf_record['status']} · 출처: {pdf_record['source']} · "
                               f"크기: {pdf_record.get('size_bytes') or 0:,} bytes · "
                               f"페이지: {pdf_record.get('page_count') or '확인 불가'} · SHA-256: {pdf_record.get('sha256', '')[:12]}")
                    if pdf_record.get("error"):
                        st.warning(f"PDF 파싱에 실패했습니다. 초록 분석을 선택할 수 있습니다. {pdf_record['error']}")
                    for warning in pdf_record.get("warnings", []):
                        st.caption(f"파싱 참고: {warning}")
                else:
                    st.caption("PDF 미확보 · 공개 출처가 확인된 논문만 자동 다운로드하며, 유료 접근 제한을 우회하지 않습니다.")
                pdf_cols = st.columns([1, 2])
                if pdf_cols[0].button("공개 PDF 확보·파싱", key=f"fetch_pdf_{selected_id}"):
                    try:
                        with st.spinner("공개 PDF를 검증하고 페이지별 텍스트를 추출하는 중입니다…"):
                            pdf_record = acquire_paper_pdf(database, selected_id, pdf_settings)
                        st.success(f"PDF 파싱 완료: {pdf_record.get('page_count')}페이지")
                        st.rerun()
                    except DashboardError as exc:
                        st.error(str(exc))
                uploaded_pdf = pdf_cols[1].file_uploader("공개 논문 PDF 직접 선택", type=["pdf"],
                                                        key=f"upload_pdf_{selected_id}",
                                                        max_upload_size=int(pdf_settings.get("max_size_mb", 50)))
                if uploaded_pdf is not None and st.button("선택 PDF 검증·파싱", key=f"parse_upload_{selected_id}"):
                    try:
                        pdf_record = upload_paper_pdf(database, selected_id, uploaded_pdf.getvalue(),
                            uploaded_pdf.name, uploaded_pdf.type, pdf_settings)
                        st.success("업로드한 PDF를 검증하고 페이지별로 파싱했습니다.")
                        st.rerun()
                    except DashboardError as exc:
                        st.error(str(exc))

                parsed_pdf = pdf_repo.parsed(selected_id)
                if parsed_pdf:
                    page_rows = parsed_pdf.get("pages", [])
                    if page_rows:
                        analysis_rows = database.analysis_results(selected_id)
                        fulltext_rows = [row for row in analysis_rows if row.get("analysis_scope", "").startswith("full_text") and row.get("status") == "completed"]
                        fulltext_analysis = fulltext_rows[0].get("analysis", {}) if fulltext_rows else {}
                        page_numbers = [item["page_number"] for item in page_rows]
                        cited_pages = sorted({page for item in fulltext_analysis.get("evidence", [])
                                              for page in (item.get("page_start"), item.get("page_end"))
                                              if page in page_numbers})
                        if cited_pages:
                            st.selectbox("AI 근거 페이지로 이동", cited_pages, key=f"pdf_citation_jump_{selected_id}",
                                         on_change=_sync_citation_page, args=(selected_id,))
                            st.caption("인용 근거 페이지를 선택하면 아래 원문 뷰어가 해당 페이지로 이동합니다.")
                        jump_key = f"pdf_citation_jump_{selected_id}"
                        initial_page = st.session_state.get(jump_key, cited_pages[0] if cited_pages else page_numbers[0])
                        page_key = f"pdf_page_choice_{selected_id}"
                        st.session_state.setdefault(page_key, initial_page)
                        selected_page = st.selectbox("원문 페이지 (AI 근거 페이지를 선택해 이동)", page_numbers,
                            index=page_numbers.index(st.session_state[page_key]) if st.session_state[page_key] in page_numbers else 0,
                            key=page_key)
                        page = page_rows[page_numbers.index(selected_page)]
                        left, right = st.columns(2)
                        with left:
                            st.markdown(f"**원문 · p. {selected_page}**")
                            for block in page.get("blocks", []):
                                if block.get("removed_margin"):
                                    continue
                                if block.get("text"):
                                    st.text(block["text"])
                                    if block.get("candidate") in {"equation_candidate", "table_candidate", "figure_caption"}:
                                        st.caption(f"자동 식별 후보: {block['candidate']} · 좌표 {block.get('bbox')}")
                        with right:
                            st.markdown(f"**AI 분석 및 해당 페이지 근거 · p. {selected_page}**")
                            found = False
                            for evidence in fulltext_analysis.get("evidence", []):
                                start, end = evidence.get("page_start"), evidence.get("page_end") or evidence.get("page_start")
                                if start is not None and start <= selected_page <= (end or start):
                                    found = True
                                    st.markdown(f"**{FIELD_LABELS.get(evidence.get('field'), evidence.get('field'))}**")
                                    st.caption(f"원문에서 확인한 인용 · 섹션 {evidence.get('section') or '확인 불가'}")
                                    st.text(evidence.get("quote", ""))
                                    st.caption("AI 해석·요약 초안 · 원문의 의미와 일치하는지는 직접 대조하세요.")
                                    st.text(fulltext_analysis.get(evidence.get("field"), "확인 불가"))
                            if not found:
                                st.caption("이 페이지를 인용하는 완료된 원문 분석이 없습니다.")
                    st.caption("수식은 텍스트·배치 휴리스틱만 사용합니다. 정확한 수식 복원은 보장되지 않으며 원본 페이지와 대조하세요.")

                analyses = database.analysis_results(selected_id)
                completed_analyses = [item for item in analyses if item["status"] == "completed"]
                if completed_analyses:
                    st.subheader("AI 분석 결과")
                    selected_analysis_index = st.selectbox(
                        "확인할 분석 결과",
                        range(len(completed_analyses)),
                        format_func=lambda index: f"{'원문' if completed_analyses[index].get('analysis_scope', '').startswith('full_text') else '초록'} · {completed_analyses[index].get('analysis_mode', 'legacy')} · {completed_analyses[index]['model']} · {completed_analyses[index]['updated_at']}",
                        key=f"analysis_record_choice_{selected_id}",
                    )
                    record = completed_analyses[selected_analysis_index]
                    review_labels = {"unreviewed": "미검토", "reviewed": "검토 완료", "revision_required": "수정 필요"}
                    st.warning("AI 생성 초안 · 연구에 인용하기 전에 원문과 대조해 검토하세요.")
                    st.caption(f"모델 {record['model']} · 범위 {record['analysis_scope']} · 모드 {record.get('analysis_mode', 'legacy')} · 완료 {record['updated_at']} · 검토 상태: {review_labels.get(record.get('review_status'), '미검토')}")
                    if record.get("omitted_sections"):
                        st.info("표준 분석에서 생략한 섹션: " + ", ".join(record["omitted_sections"]))
                    _display_analysis(record["analysis"] or {})
                    review_cols = st.columns(3)
                    for col, status, label in zip(review_cols, ("unreviewed", "reviewed", "revision_required"), ("미검토로 설정", "검토 완료", "수정 필요")):
                        if col.button(label, key=f"review_{status}_{record['cache_key']}"):
                            database.set_review_status(record["cache_key"], status)
                            st.rerun()
                else:
                    st.info("아직 AI 요약이 없습니다.")

                analysis_scope = st.radio("분석 범위", ["초록", "원문"], horizontal=True,
                    help="원문 분석은 검증·파싱된 공개 PDF를 사용하며, 없으면 초록 분석으로 전환하세요.",
                    key=f"analysis_scope_{selected_id}")
                scope_value = "full_text" if analysis_scope == "원문" else "abstract"
                mode_labels = {"빠른 분석": "quick", "표준 분석": "standard", "심층 분석": "deep"}
                configured_mode = summarizer_config.analysis_mode
                mode_label = st.selectbox("분석 모드", list(mode_labels),
                    index=list(mode_labels.values()).index(configured_mode), key=f"analysis_mode_{selected_id}",
                    help="빠른 분석은 초록 중심, 표준 분석은 주요 섹션, 심층 분석은 전체 본문과 페이지 근거를 사용합니다.")
                analysis_mode = mode_labels[mode_label]
                if analysis_mode == "quick":
                    scope_value = "abstract"
                    st.caption("빠른 분석에서는 초록만 처리합니다.")
                if scope_value == "full_text" and not pdf_repo.parsed(selected_id):
                    st.warning("파싱된 PDF가 없어 원문 분석을 사용할 수 없습니다. 초록을 선택하거나 PDF를 먼저 확보하세요.")
                if st.button("선택 논문 요약하기", type="primary", key=f"summarize_{selected_id}_{scope_value}_{analysis_mode}"):
                    try:
                        job_id, created = _enqueue_analysis(database, selected_id, model, scope_value, analysis_mode)
                        start_worker(database.path, _queued_job_handler(database.path, config_path))
                        st.success(f"분석 작업 {'등록 완료' if created else '이미 대기 중'} · {job_id[:8]} · 작업 관리에서 진행률 확인")
                    except (DashboardError, DatabaseError, OSError, ValueError, sqlite3.Error) as exc:
                        st.error(f"분석 작업 등록 실패: {exc}\n확인: SQLite 쓰기 권한과 분석 범위를 확인하세요.")

            st.subheader("보고서 내보내기")
            report_options = [paper["paper_id"] for paper in papers]
            report_ids = st.multiselect("보고서에 포함할 현재 페이지 논문", options=report_options,
                format_func=lambda paper_id: _paper_label(next(p for p in papers if p["paper_id"] == paper_id)),
                key="report_paper_ids")
            report_papers = [paper for paper in papers if paper["paper_id"] in set(report_ids)]
            analyses_by_paper = database.analysis_results_many(report_ids)
            report_cols = st.columns(2)
            report_cols[0].download_button(
                "Markdown 보고서 다운로드",
                data=build_markdown_report(report_papers, analyses_by_paper),
                file_name="stat_research_report.md",
                mime="text/markdown",
                width="stretch",
            )
            report_cols[1].download_button(
                "CSV 목록 다운로드",
                data=build_csv_report(report_papers, analyses_by_paper),
                file_name="stat_research_papers.csv",
                mime="text/csv; charset=utf-8",
                width="stretch",
            )
            _render_quality_evaluation(database, papers, summarizer_config, config_path)
        else:
            st.info("논문이 없습니다. 왼쪽에서 관심 분야와 기간을 설정해 검색하세요.")

        latest_run = st.session_state.get("latest_search_run_id")
        if latest_run and database.get_search(latest_run):
            with st.expander("검색 결과 관련성 평가"):
                st.caption("주제 관련성 평가이며 논문 자체의 학술 품질 판정은 아닙니다. 초록 근거가 없으면 확인 불가로 남깁니다.")
                query_text = st.text_input("평가 주제", value=", ".join(search_config.keywords), key="relevance_query")
                if st.button("로컬 AI 관련성 평가를 작업 대기열에 추가", key="run_relevance"):
                    options = raw_settings.get("search", {}).get("relevance", {})
                    try:
                        keywords = parse_keywords(query_text)
                        queue = JobQueue(database.path)
                        try:
                            job_id, created = queue.enqueue("relevance", {"search_run_id": latest_run, "model": summarizer_config.relevance_model},
                                [{"item_key": latest_run, "search_run_id": latest_run, "query": query_text,
                                  "keywords": list(keywords), "model": summarizer_config.relevance_model}])
                        finally:
                            queue.close()
                        start_worker(database.path, _queued_job_handler(database.path, config_path))
                        st.success(f"관련성 평가 작업 {'등록 완료' if created else '이미 대기 중'} · {job_id[:8]} · 작업 관리에서 상태 확인")
                    except (DashboardError, DatabaseError, OSError, ValueError, sqlite3.Error) as exc:
                        st.error(f"관련성 평가 작업 등록 실패: {exc}\n확인: 검색 기록과 주제 입력, SQLite 쓰기 권한을 확인하세요.")
                metric_hash = hashlib.sha256(query_text.strip().casefold().encode()).hexdigest()
                labels = database.relevance_labels(metric_hash)
                if labels:
                    ranked_rows = database.search_results(latest_run)
                    ranked_rows.sort(key=lambda row: (row.get("relevance_score") is None,
                        -(row.get("relevance_score") or 0), row.get("result_rank", 0)))
                    if ranked_rows:
                        metric_values = ranking_metrics([row["paper_id"] for row in ranked_rows],
                            {paper_id for paper_id, relevant in labels.items() if relevant}, min(10, len(ranked_rows)))
                        st.write(f"사용자 라벨 {len(labels)}편 · P@10 {metric_values['precision_at_k']:.3f} · "
                                 f"Recall@10 {metric_values['recall_at_k'] if metric_values['recall_at_k'] is not None else 'N/A'} · "
                                 f"nDCG@10 {metric_values['ndcg_at_k'] if metric_values['ndcg_at_k'] is not None else 'N/A'}")

        _render_search_history(database, search_config.output_csv)
    finally:
        database.close()


if __name__ == "__main__":
    main()
