"""Streamlit 웹 대시보드 화면."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Any

import streamlit as st

from stat_research_ai.analysis.summarizer import AnalysisStore, SummarizerError, load_config as load_summarizer_config
from stat_research_ai.dashboard.reporting import FIELD_LABELS, build_csv_report, build_markdown_report
from stat_research_ai.dashboard.service import (
    DashboardError,
    make_search_config,
    perform_search,
    summarize_paper,
)
from stat_research_ai.sources.openalex import OpenAlexError, load_config as load_search_config
from stat_research_ai.storage.database import DatabaseError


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
                    st.markdown(f"- {item}")
            else:
                st.write(value)
    evidence = analysis.get("evidence", [])
    if evidence:
        st.subheader("원문 근거")
        for item in evidence:
            location = item.get("section") or "섹션 정보 없음"
            if item.get("page_start") is not None:
                location += f", p. {item['page_start']}"
                if item.get("page_end") not in (None, item.get("page_start")):
                    location += f"–{item['page_end']}"
            st.markdown(f"- **{item.get('field', '')}** · {location}: “{item.get('quote', '')}”")


def _paper_label(paper: dict[str, Any]) -> str:
    """선택 상자에 제목·연도·DOI 일부를 간결히 표시합니다."""

    year = str(paper.get("publication_year") or paper.get("publication_date", "")[:4] or "연도 미상")
    status = "★ " if paper.get("is_favorite") else ""
    return f"{status}{paper.get('title') or '제목 없음'} · {year}"


def _render_sidebar(search_config: Any, summarizer_config: Any, database: AnalysisStore) -> str:
    """검색 조건과 로컬 요약 모델 선택 컨트롤을 표시합니다."""

    st.sidebar.header("검색 설정")
    with st.sidebar.form("paper_search_form"):
        keyword_text = st.text_area(
            "관심 분야 및 검색 키워드 (한 줄에 하나씩)",
            value="\n".join(search_config.keywords),
            height=170,
            help="여러 관심 분야를 각각 입력하면 검색어별 결과를 통합합니다.",
        )
        col_start, col_end = st.columns(2)
        date_from = col_start.date_input("시작일", value=search_config.date_from)
        date_to = col_end.date_input("종료일", value=search_config.date_to)
        max_results = st.number_input(
            "최대 논문 수", min_value=1, max_value=10_000, value=search_config.max_results, step=5
        )
        submitted = st.form_submit_button("논문 검색", type="primary", width="stretch")

    if submitted:
        try:
            selected_search = make_search_config(
                search_config, keyword_text, date_from, date_to, int(max_results)
            )
            with st.spinner("OpenAlex에서 논문을 검색하고 저장하는 중입니다…"):
                search_run_id, count = perform_search(selected_search, database)
            st.sidebar.success(f"검색 완료: {count}편 · 이력 {search_run_id[:8]}")
        except (DashboardError, OpenAlexError, DatabaseError) as exc:
            st.sidebar.error(f"검색 실패: {exc}")

    st.sidebar.divider()
    st.sidebar.header("로컬 AI 모델")
    default_model = summarizer_config.model
    model_index = (
        summarizer_config.available_models.index(default_model)
        if default_model in summarizer_config.available_models
        else 0
    )
    model = st.sidebar.selectbox(
        "요약 모델", options=summarizer_config.available_models, index=model_index
    )
    st.sidebar.caption("설정 목록에서 모델을 고릅니다. 실행 전에 로컬 설치 여부를 확인하며 자동 다운로드하지 않습니다.")
    return model


def _render_search_history(database: AnalysisStore) -> None:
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
                    "검색어": ", ".join(item.get("query", {}).get("keywords", [])),
                }
                for item in history
            ],
            hide_index=True,
            width="stretch",
        )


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
        search_config, summarizer_config, _ = _load_project_settings()
        database = AnalysisStore(summarizer_config.database_path)
    except (OpenAlexError, SummarizerError, DatabaseError, OSError) as exc:
        st.error(f"설정 또는 데이터베이스를 열 수 없습니다: {exc}")
        st.stop()

    try:
        model = _render_sidebar(search_config, summarizer_config, database)
        all_papers = database.list_papers(limit=1000)
        favorite_count = sum(bool(item["is_favorite"]) for item in all_papers)
        unread_count = sum(not bool(item["is_read"]) for item in all_papers)

        metric_cols = st.columns(3)
        metric_cols[0].metric("저장 논문", len(all_papers))
        metric_cols[1].metric("즐겨찾기", favorite_count)
        metric_cols[2].metric("읽지 않음", unread_count)

        st.subheader("논문 목록")
        list_controls = st.columns([2, 1, 1])
        list_filter = list_controls[0].radio(
            "목록 보기", ("전체", "즐겨찾기", "읽지 않음"), horizontal=True, label_visibility="collapsed"
        )
        if list_filter == "즐겨찾기":
            papers = database.list_papers(favorite=True, limit=1000)
        elif list_filter == "읽지 않음":
            papers = database.list_papers(read=False, limit=1000)
        else:
            papers = all_papers
        list_controls[1].caption(f"표시 {len(papers)}편")
        list_controls[2].caption("최대 1,000편 표시")

        if papers:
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
            selected_id = st.selectbox(
                "상세 정보를 볼 논문",
                options=[paper["paper_id"] for paper in papers],
                format_func=lambda paper_id: _paper_label(next(p for p in papers if p["paper_id"] == paper_id)),
                key="selected_paper_id",
            )
            selected_paper = next(paper for paper in papers if paper["paper_id"] == selected_id)

            with st.container(border=True):
                st.header(selected_paper.get("title") or "제목 없음")
                meta_cols = st.columns(4)
                meta_cols[0].caption(f"저자 · {selected_paper.get('authors') or '확인 불가'}")
                meta_cols[1].caption(f"출판일 · {selected_paper.get('publication_date') or '확인 불가'}")
                meta_cols[2].caption(f"학술지 · {selected_paper.get('journal') or '확인 불가'}")
                meta_cols[3].caption(f"DOI · {selected_paper.get('doi') or '없음'}")
                if selected_paper.get("landing_page_url"):
                    st.link_button("논문 페이지 열기", selected_paper["landing_page_url"])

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
                    st.write(selected_paper.get("abstract") or "초록이 저장되어 있지 않습니다.")

                analyses = database.analysis_results(selected_id)
                completed_analyses = [item for item in analyses if item["status"] == "completed"]
                if completed_analyses:
                    st.subheader("AI 분석 결과")
                    for record in completed_analyses:
                        st.caption(
                            f"모델 {record['model']} · 범위 {record['analysis_scope']} · "
                            f"완료 {record['updated_at']}"
                        )
                        _display_analysis(record["analysis"] or {})
                        break
                else:
                    st.info("아직 AI 요약이 없습니다.")

                if st.button("선택 논문 요약하기", type="primary", key=f"summarize_{selected_id}"):
                    try:
                        with st.spinner(f"{model} 모델로 논문을 분석하는 중입니다…"):
                            summarize_paper(database, selected_id, summarizer_config, model)
                        st.success("요약을 SQLite에 저장했습니다.")
                        st.rerun()
                    except DashboardError as exc:
                        st.error(f"요약 실패: {exc}")

            st.subheader("보고서 내보내기")
            analyses_by_paper = {
                paper["paper_id"]: database.analysis_results(paper["paper_id"]) for paper in papers
            }
            report_cols = st.columns(2)
            report_cols[0].download_button(
                "Markdown 보고서 다운로드",
                data=build_markdown_report(papers, analyses_by_paper),
                file_name="stat_research_report.md",
                mime="text/markdown",
                width="stretch",
            )
            report_cols[1].download_button(
                "CSV 목록 다운로드",
                data=build_csv_report(papers, analyses_by_paper),
                file_name="stat_research_papers.csv",
                mime="text/csv; charset=utf-8",
                width="stretch",
            )
        else:
            st.info("논문이 없습니다. 왼쪽에서 관심 분야와 기간을 설정해 검색하세요.")

        _render_search_history(database)
    finally:
        database.close()


if __name__ == "__main__":
    main()
