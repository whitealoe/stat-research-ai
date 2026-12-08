"""실제 공개 arXiv 논문 5편의 PDF 다운로드·파싱·Ollama 분석을 점검합니다."""

from __future__ import annotations

import json
import tempfile
import time
from datetime import date
from pathlib import Path

import ollama
import requests

from stat_research_ai.analysis.summarizer import AnalysisStore, _require_field_evidence, load_config, process_papers
from stat_research_ai.pdf.fetcher import PDFAsset, PDFDownloader
from stat_research_ai.pdf.parser import PyMuPDFParser, page_sections
from stat_research_ai.pdf.repository import PDFRepository
from stat_research_ai.sources.arxiv import ArxivAdapter
from stat_research_ai.sources.common import SearchRequest


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    destination = root / "data" / "pdf"
    destination.mkdir(parents=True, exist_ok=True)
    adapter = ArxivAdapter(timeout_seconds=30, max_retries=2, request_delay_seconds=0)
    batch = adapter.search(SearchRequest("survival analysis", date(2010, 1, 1), date.today(), 20))
    candidates = [paper for paper in batch.papers if paper.get("arxiv_id") and paper.get("abstract")]
    if len(candidates) < 5:
        raise RuntimeError(f"실제 공개 arXiv 검색에서 분석 가능한 후보가 5편 미만입니다: {len(candidates)}")

    previous_path = root / "reports" / "phase2_2_pdf_validation.json"
    previous = json.loads(previous_path.read_text(encoding="utf-8")) if previous_path.exists() else {}
    previous_rows = {item["arxiv_id"]: item for item in previous.get("papers", [])}
    report: list[dict] = []
    downloader = PDFDownloader(destination, max_size_mb=50, timeout_seconds=45, max_redirects=5)
    parser = PyMuPDFParser(max_pages=500)
    config = load_config(root / "config.yaml")
    client = ollama.Client(host=config.base_url, timeout=config.timeout_seconds)
    installed = {str(item.get("model") or item.get("name")) for item in client.list().get("models", [])}
    model = "qwen3:8b" if "qwen3:8b" in installed else config.model_for_role("deep_analysis")
    if model not in installed:
        raise RuntimeError(f"심층 분석 모델 {model}이 로컬 Ollama에 없습니다.")
    config = type(config)(**{**config.__dict__, "model": model, "deep_analysis_model": model,
                             "max_output_tokens": 1900, "max_retries": 1})

    with tempfile.TemporaryDirectory(prefix="statresearch-pdf-smoke-") as temp_dir:
        store = AnalysisStore(Path(temp_dir) / "smoke.sqlite")
        repository = PDFRepository(store)
        for candidate in candidates:
            if len(report) >= 5:
                break
            previous_row = previous_rows.get(candidate["arxiv_id"], {})
            if previous_row.get("analysis_status") == "completed" and previous_row.get("retested_with_current_model"):
                saved_row = dict(previous_row)
                saved_row["model"] = model
                report.append(saved_row)
                continue
            record = {**candidate, "metadata": candidate}
            item = {"arxiv_id": candidate["arxiv_id"], "title": candidate["title"],
                    "abstract": candidate["abstract"], "source": "arxiv", "metadata": record}
            paper_id = store.upsert_paper(item)
            row = {"arxiv_id": candidate["arxiv_id"], "title": candidate["title"],
                   "landing_page_url": candidate.get("landing_page_url"), "status": "download_failed"}
            try:
                pdf_url = f"https://arxiv.org/pdf/{candidate['arxiv_id']}"
                existing_pdf = root / previous_row["pdf"] if previous_row.get("pdf") else None
                if existing_pdf and existing_pdf.is_file():
                    import hashlib
                    bytes_pdf = existing_pdf.read_bytes()
                    asset = PDFAsset(hashlib.sha256(bytes_pdf).hexdigest(), existing_pdf, len(bytes_pdf), pdf_url, "arxiv")
                else:
                    asset = downloader.download(pdf_url, "arxiv")
                parsed = parser.parse(str(asset.path))
                repository.save(paper_id, asset, parsed)
                row.update({"sha256": asset.sha256, "bytes": asset.size_bytes,
                            "pdf": str(asset.path.relative_to(root)), "status": "parsed",
                            "pages": parsed["page_count"], "sections": len(parsed["sections"]),
                            "text_characters": len(parsed["full_text"]), "warnings": parsed["warnings"]})
                analysis_paper = {**item, "paper_id": paper_id, "sections": [
                    {"section": section["name"], "text": section["text"],
                     "page_start": section["page_start"], "page_end": section["page_end"]}
                    for section in page_sections(parsed)], "full_text": ""}
                started = time.monotonic()
                stats = process_papers([analysis_paper], config, store, ollama_client=client, role="deep_analysis")
                elapsed = time.monotonic() - started
                analyses = store.analysis_results(paper_id)
                completed = next((result for result in analyses if result.get("analysis_scope", "").startswith("full_text")
                                  and result["status"] == "completed"), None)
                row.update({"analysis_status": "completed" if completed else "failed",
                            "analysis_seconds": round(elapsed, 2), "chunk_count": completed.get("chunk_count") if completed else None,
                            "model": config.model_for_role("deep_analysis"), "retested_with_current_model": True,
                            "prompt_version": completed.get("prompt_version") if completed else None,
                            "stats": {"analyzed": stats.analyzed, "failed": stats.failed}})
                if not completed:
                    failed_row = store.connection.execute(
                        "SELECT last_error FROM paper_analyses WHERE paper_id=? ORDER BY updated_at DESC LIMIT 1",
                        (paper_id,),
                    ).fetchone()
                    row["analysis_error"] = failed_row["last_error"] if failed_row else "결과 행을 찾지 못했습니다."
                if completed:
                    row["analysis"] = completed["analysis"]
                    row["analysis_fields_present"] = sorted(completed["analysis"].keys())
                    row["verified_evidence_count"] = len(completed["analysis"].get("evidence", []))
                    row["equation_output"] = completed["analysis"].get("main_equations")
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"
            report.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
        store.close()

    output = root / "reports" / "phase2_2_pdf_validation.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    for row in report:
        if isinstance(row.get("analysis"), dict):
            original = dict(row["analysis"])
            row["analysis"] = _require_field_evidence(row["analysis"])
            downgraded = [field for field, value in original.items()
                          if field != "unknown_information" and field in row["analysis"] and value != row["analysis"][field]
                          and row["analysis"][field] in ("확인 불가", ["확인 불가"])]
            row["safety_downgraded_fields"] = list(dict.fromkeys([*row.get("safety_downgraded_fields", []), *downgraded]))
            row["verified_evidence_count"] = len(row["analysis"].get("evidence", []))
            row["analysis_scope"] = "full_text"
    output.write_text(json.dumps({"source": "arXiv API", "query": "survival analysis", "api_calls": batch.api_calls,
                                  "model": model, "generation_settings": {
                                      "context_length": config.context_length,
                                      "max_output_tokens": config.max_output_tokens,
                                      "chunk_size_tokens": config.chunk_size_tokens,
                                      "chunk_overlap_tokens": config.chunk_overlap_tokens,
                                      "max_retries": config.max_retries,
                                  }, "papers": report}, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# Phase 2.2 PDF 실제 검증", "", f"출처: arXiv API · 검색어: survival analysis · 모델: {model}",
             "", "수식 추출은 텍스트·배치 휴리스틱이며 정확한 복원을 보장하지 않습니다. AI 요약은 검토 초안입니다.", "",
             "| 논문 | 페이지 | 분석 상태 | 시간(초) | 근거 수 |", "|---|---:|---|---:|---:|"]
    for row in report:
        title = str(row.get("title", "제목 없음")).replace("|", "\\|")
        lines.append(f"| [{title}](https://arxiv.org/abs/{row.get('arxiv_id', '')}) | {row.get('pages', '—')} | {row.get('analysis_status', 'not_run')} | {row.get('analysis_seconds', '—')} | {row.get('verified_evidence_count', 0)} |")
    fields = ("research_background", "research_purpose", "statistical_model", "model_assumptions",
              "estimation_method", "main_equations", "theoretical_properties", "simulation_design",
              "real_data_analysis", "evaluation_metrics", "main_results", "conclusions", "limitations", "future_research")
    for number, row in enumerate(report, start=1):
        lines.extend(["", f"## {number}. {row.get('title', '제목 없음')}", "", f"[arXiv 원문](https://arxiv.org/abs/{row.get('arxiv_id', '')})", ""])
        analysis = row.get("analysis") or {}
        for field in fields:
            value = analysis.get(field, "확인 불가")
            rendered = "; ".join(map(str, value)) if isinstance(value, list) else str(value)
            lines.append(f"- **{field}:** {rendered}")
        if row.get("analysis_error") or row.get("error"):
            lines.append("- **오류:** " + str(row.get("analysis_error") or row.get("error")))
        lines.extend(["", "### 페이지 근거", ""])
        for evidence in analysis.get("evidence", []):
            location = f"p. {evidence.get('page_start', '?')}"
            if evidence.get("page_end") not in (None, evidence.get("page_start")):
                location += f"–{evidence['page_end']}"
            lines.append(f"- {evidence.get('field')}, {location}, {evidence.get('section') or '섹션 미식별'}: “{evidence.get('quote', '')}”")
        for warning in row.get("warnings", []):
            lines.append("- 파싱 경고: " + str(warning))
    markdown_output = root / "reports" / "phase2_2_pdf_validation.md"
    markdown_output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"REPORT={output}")
    print(f"MARKDOWN={markdown_output}")


if __name__ == "__main__":
    main()
