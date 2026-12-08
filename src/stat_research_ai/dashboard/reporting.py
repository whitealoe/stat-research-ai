"""대시보드에서 내려받을 Markdown·CSV 보고서 생성."""

from __future__ import annotations

import csv
import io
from html import escape
from typing import Any


FIELD_LABELS = {
    "research_background": "연구 배경",
    "research_purpose": "연구 목적",
    "statistical_model": "통계 모형",
    "model_assumptions": "모형 가정",
    "estimation_method": "추정 방법",
    "main_equations": "주요 수식",
    "evaluation_metrics": "평가 지표",
    "main_results": "주요 결과",
    "theoretical_properties": "이론적 성질",
    "simulation_design": "시뮬레이션 설계",
    "real_data_analysis": "실제 자료 분석",
    "conclusions": "결론",
    "limitations": "한계",
    "future_research": "후속 연구",
}


def _text(value: Any) -> str:
    if isinstance(value, list):
        return "; ".join(str(item) for item in value)
    return str(value or "확인 불가")


def _latest_analysis(analyses: dict[str, list[dict[str, Any]]], paper_id: str) -> dict[str, Any]:
    return next(
        (row.get("analysis") or {} for row in analyses.get(paper_id, []) if row.get("status") == "completed"),
        {},
    )


def build_markdown_report(
    papers: list[dict[str, Any]], analyses: dict[str, list[dict[str, Any]]]
) -> str:
    """논문 메타데이터·요약·근거를 Markdown 보고서로 만듭니다."""

    sections = ["# 논문 리서치 보고서", "", f"논문 수: {len(papers)}", ""]
    for index, paper in enumerate(papers, start=1):
        analysis = _latest_analysis(analyses, paper["paper_id"])
        title = escape(str(paper.get("title") or "제목 없음"))
        sections.extend(
            [
                f"## {index}. {title}",
                "",
                f"- 저자: {escape(str(paper.get('authors') or '확인 불가'))}",
                f"- 출판일: {escape(str(paper.get('publication_date') or '확인 불가'))}",
                f"- 학술지: {escape(str(paper.get('journal') or '확인 불가'))}",
                f"- DOI: {escape(str(paper.get('doi') or '확인 불가'))}",
                f"- 관련성 점수: {paper.get('relevance_score') if paper.get('relevance_score') is not None else '확인 불가'}",
                f"- 분석 범위: {escape(str(next((row.get('analysis_scope') for row in analyses.get(paper['paper_id'], []) if row.get('status') == 'completed'), '분석 없음')))}",
                "",
                "### 초록",
                "",
                escape(str(paper.get("abstract") or "초록 없음")),
                "",
                "### AI 분석",
                "",
            ]
        )
        if analysis:
            review_status = next((row.get("review_status", "unreviewed") for row in analyses.get(paper["paper_id"], []) if row.get("status") == "completed"), "unreviewed")
            review_label = {"unreviewed": "미검토", "reviewed": "검토 완료", "revision_required": "수정 필요"}.get(review_status, "미검토")
            sections.extend(["> AI 생성 초안 · 검토 상태: " + review_label, "", "인용 문자열 일치 확인과 의미적 정확성 평가는 별개입니다.", ""])
            for field, label in FIELD_LABELS.items():
                sections.append(f"- **{label}:** {escape(_text(analysis.get(field)))}")
            evidence = analysis.get("evidence", [])
            if evidence:
                sections.extend(["", "### 원문 근거", ""])
                for item in evidence:
                    location = item.get("section") or "섹션 정보 없음"
                    if item.get("page_start") is not None:
                        location += f", p. {item['page_start']}"
                        if item.get("page_end") not in (None, item.get("page_start")):
                            location += f"–{item['page_end']}"
                    sections.append(f"- {escape(str(item.get('field', '')))} ({escape(location)}): “{escape(str(item.get('quote', '')))}”")
        else:
            sections.append("요약 분석 결과가 없습니다.")
        sections.extend(["", "---", ""])
    return "\n".join(sections)


def build_csv_report(
    papers: list[dict[str, Any]], analyses: dict[str, list[dict[str, Any]]]
) -> str:
    """논문 메타데이터와 주요 요약 필드를 CSV로 내보냅니다."""

    columns = [
        "paper_id", "title", "doi", "authors", "publication_date", "journal", "relevance_score",
        "is_favorite", "is_read", "research_purpose", "statistical_model", "model_assumptions",
        "research_background", "estimation_method", "main_equations", "evaluation_metrics", "main_results",
        "theoretical_properties", "simulation_design", "real_data_analysis", "conclusions", "limitations", "future_research",
        "ai_generated", "review_status",
    ]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for paper in papers:
        analysis = _latest_analysis(analyses, paper["paper_id"])
        row = {column: paper.get(column, "") for column in columns}
        row["ai_generated"] = bool(analysis)
        row["review_status"] = next(
            (record.get("review_status", "unreviewed") for record in analyses.get(paper["paper_id"], []) if record.get("status") == "completed"),
            "unreviewed" if analysis else "not_analyzed",
        )
        for field in FIELD_LABELS:
            row[field] = _text(analysis.get(field)) if analysis else "확인 불가"
        writer.writerow(row)
    return "\ufeff" + output.getvalue()
