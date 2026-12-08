"""실제 출처·Ollama를 사용하는 격리형 Streamlit 통합 검증기.

기본 config.yaml과 DB/PDF 경로를 수정하지 않습니다. 실행 결과는 터미널에만
요약되며, 임시 검증 DB와 다운로드 PDF는 실행 종료 후 정리합니다.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import date
from pathlib import Path
from unittest.mock import patch

import yaml
from streamlit.testing.v1 import AppTest

from stat_research_ai.analysis.summarizer import AnalysisStore
from stat_research_ai.dashboard.jobs import JobQueue


ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "src/stat_research_ai/dashboard/app.py"


def _widget(collection, label: str):
    """Streamlit AppTest 요소를 라벨로 찾아 테스트 흐름을 읽기 쉽게 합니다."""
    return next(item for item in collection if item.label == label)


def _wait_for_latest_job(database_path: Path, job_type: str, timeout_seconds: float) -> dict:
    """Phase 2.4.3의 비동기 작업이 완료될 때까지 격리 DB의 큐 상태를 확인합니다."""
    deadline = time.monotonic() + timeout_seconds
    last_report = 0.0
    while time.monotonic() < deadline:
        with JobQueue(database_path) as queue:
            jobs = [row for row in queue.list_jobs(100) if row["job_type"] == job_type]
        if jobs:
            job = jobs[0]
            if job["status"] == "completed":
                if job["failed_items"]:
                    errors = [item.get("error") for item in job.get("items", []) if item.get("error")]
                    raise AssertionError(f"{job_type} 작업 항목 실패: {errors}")
                return job
            if job["status"] in {"failed", "cancelled"}:
                item_errors = [item.get("error") for item in job.get("items", []) if item.get("error")]
                raise AssertionError(f"{job_type} 작업 {job['status']}: {job.get('error')} · 항목 오류: {item_errors}")
            if time.monotonic() - last_report >= 30:
                print(f"[live] {job_type} 작업 진행: {job['status']} · 완료 {job['completed_items']}/{job['total_items']} · 경과 {int(time.monotonic() - (deadline - timeout_seconds))}초", flush=True)
                last_report = time.monotonic()
        time.sleep(0.25)
    raise TimeoutError(f"{job_type} 작업이 {timeout_seconds:g}초 안에 끝나지 않았습니다.")


def main() -> int:
    source_config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="statresearch-phase241-") as temp_dir:
        work = Path(temp_dir)
        config = source_config
        config["openalex"]["keywords"] = ["survival analysis"]
        config["openalex"]["date_from"] = "2000-01-01"
        config["openalex"]["date_to"] = date.today().isoformat()
        config["openalex"]["max_results"] = 5
        config["openalex"]["output_csv"] = str(work / "search.csv")
        config["search"]["enabled_sources"] = ["openalex", "pubmed", "arxiv"]
        config["search"]["per_keyword_limit"] = 2
        config["search"]["relevance"]["auto_evaluate_after_search"] = True
        config["search"]["relevance"]["max_ai_candidates"] = 1
        config["database"]["path"] = str(work / "papers.sqlite")
        config["pdf"]["storage_path"] = str(work / "pdf")
        config["summarizer"]["model_roles"]["general_summary"] = "qwen3:8b"
        config["summarizer"]["model_roles"]["relevance"] = "qwen3:8b"
        config_path = work / "config.yaml"
        config_path.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8")

        with patch.dict(os.environ, {"STATRESEARCH_CONFIG": str(config_path), "PYTHONPATH": str(ROOT / "src")}):
            app = AppTest.from_file(str(APP_PATH)).run(timeout=180)
            if app.exception:
                raise AssertionError(f"대시보드 시작 실패: {app.exception[0].value}")

            _widget(app.radio, "메뉴").set_value("논문 검색").run(timeout=60)
            _widget(app.text_area, "관심 분야 및 검색 키워드").set_value("survival analysis")
            for item in app.date_input:
                if item.label == "시작일":
                    item.set_value(date(2020, 1, 1))
                elif item.label == "종료일":
                    item.set_value(date.today())
            _widget(app.number_input, "최대 논문 수").set_value(5)
            _widget(app.button, "논문 검색").click().run(timeout=180)
            if app.exception:
                raise AssertionError(f"실제 다중 출처 검색 흐름 실패: {app.exception[0].value}")
            search_job = _wait_for_latest_job(work / "papers.sqlite", "search", 900)
            app.run(timeout=60)
            print(f"[live] 검색 worker 완료: {search_job['job_id'][:8]}", flush=True)
            print("[live] 실제 출처 검색·관련성 평가 UI 완료", flush=True)
            _widget(app.radio, "메뉴").set_value("논문 보관함").run(timeout=60)

            with AnalysisStore(work / "papers.sqlite") as database:
                papers = database.list_papers(limit=50)
                runs = database.search_history(limit=1)
                if not 3 <= len(papers) <= 5:
                    raise AssertionError(f"실제 통합 검색 논문 수가 3~5편 범위를 벗어남: {len(papers)}")
                if not runs or runs[0]["status"] != "completed":
                    raise AssertionError("검색 이력이 완료 상태로 저장되지 않았습니다.")
                sources = sorted({item["source"] for item in database.source_history(runs[0]["search_run_id"])})
                arxiv_papers = [item for item in papers if any(row["source"] == "arxiv" for row in database.paper_sources(item["paper_id"]))]
                abstract_targets = []
                for source in ("openalex", "pubmed", "arxiv"):
                    found = next((item for item in papers if item.get("abstract") and
                                  any(row["source"] == source for row in database.paper_sources(item["paper_id"]))), None)
                    if found and found["paper_id"] not in {paper["paper_id"] for paper in abstract_targets}:
                        abstract_targets.append(found)
                if len(abstract_targets) < 3:
                    raise AssertionError("서로 다른 출처에서 초록 분석 대상 3편을 찾지 못했습니다.")
                pdf_target = next((item for item in arxiv_papers if "crossing points" in (item.get("title") or "").casefold()), None)
                if pdf_target is None:
                    pdf_target = min(arxiv_papers, key=lambda item: len(item.get("abstract") or ""), default=None)
                if not pdf_target:
                    raise AssertionError("공개 PDF 검증에 사용할 arXiv 논문을 찾지 못했습니다.")

            analysis_results = []
            for paper in abstract_targets[:3]:
                _widget(app.selectbox, "상세 정보를 볼 논문").set_value(paper["paper_id"]).run(timeout=60)
                _widget(app.button, "선택 논문 요약하기").click().run(timeout=600)
                if app.exception:
                    raise AssertionError(f"초록 분석 UI 실행 실패 ({paper['title']}): {app.exception[0].value}")
                analysis_job = _wait_for_latest_job(work / "papers.sqlite", "analysis", 1800)
                app.run(timeout=60)
                with AnalysisStore(work / "papers.sqlite") as database:
                    rows = database.analysis_results(paper["paper_id"])
                    summary = next((row for row in rows if row["analysis_scope"] == "abstract" and row["status"] == "completed"), None)
                    if not summary:
                        raise AssertionError(f"초록 분석 결과가 DB에서 조회되지 않음: {paper['title']}")
                    analysis_results.append({"paper_id": paper["paper_id"], "cache_key": summary["cache_key"], "model": summary["model"]})
                _widget(app.button, "검토 완료").click().run(timeout=60)
                if app.exception:
                    raise AssertionError(f"검토 상태 UI 저장 실패: {app.exception[0].value}")
                print(f"[live] 초록 분석·검토 저장 완료: {paper['title']}", flush=True)

            # UI에서 동일 분석을 다시 요청해 완료 캐시가 재사용되고 저장 레코드가 늘지 않는지 확인합니다.
            cache_probe = abstract_targets[0]
            with AnalysisStore(work / "papers.sqlite") as database:
                before = database.analysis_results(cache_probe["paper_id"])
            _widget(app.selectbox, "상세 정보를 볼 논문").set_value(cache_probe["paper_id"]).run(timeout=60)
            _widget(app.button, "선택 논문 요약하기").click().run(timeout=600)
            if app.exception:
                raise AssertionError(f"캐시 재사용 경로 실패: {app.exception[0].value}")
            with AnalysisStore(work / "papers.sqlite") as database:
                after = database.analysis_results(cache_probe["paper_id"])
                if len(before) != len(after):
                    raise AssertionError("완료 분석을 재실행할 때 분석 행이 추가되었습니다.")
                if not any(row.get("review_status") == "reviewed" for row in after):
                    raise AssertionError("사용자 검토 상태가 영속 저장되지 않았습니다.")
            _widget(app.button, "☆ 즐겨찾기 추가").click().run(timeout=60)
            _widget(app.button, "읽음으로 표시").click().run(timeout=60)
            with AnalysisStore(work / "papers.sqlite") as database:
                current = database.get_paper(cache_probe["paper_id"])
                if not current["is_favorite"] or not current["is_read"]:
                    raise AssertionError("즐겨찾기/읽음 상태 UI 저장 실패")
            _widget(app.multiselect, "보고서에 포함할 현재 페이지 논문").set_value([cache_probe["paper_id"]]).run(timeout=60)
            markdown_download = _widget(app.get("download_button"), "Markdown 보고서 다운로드")
            csv_download = _widget(app.get("download_button"), "CSV 목록 다운로드")
            markdown_download.click().run(timeout=60)
            csv_download.click().run(timeout=60)
            if app.exception:
                raise AssertionError(f"보고서 내보내기 UI 실행 실패: {app.exception[0].value}")

            # 공개 arXiv PDF를 UI에서 내려받아 파싱한 뒤 같은 UI에서 원문 분석합니다.
            print("[live] 공개 arXiv PDF 다운로드·파싱 시작", flush=True)
            _widget(app.selectbox, "상세 정보를 볼 논문").set_value(pdf_target["paper_id"]).run(timeout=60)
            _widget(app.button, "공개 PDF 확보·파싱").click().run(timeout=300)
            if app.exception:
                raise AssertionError(f"공개 PDF UI 수집/파싱 실패: {app.exception[0].value}")
            with AnalysisStore(work / "papers.sqlite") as database:
                from stat_research_ai.pdf.repository import PDFRepository
                parsed = PDFRepository(database).parsed(pdf_target["paper_id"])
                if not parsed or not parsed.get("pages"):
                    raise AssertionError("다운로드한 공개 PDF 페이지 텍스트가 저장되지 않았습니다.")
                print(f"[live] PDF 페이지별 파싱 확인: {pdf_target['title']} · {len(parsed['pages'])}페이지", flush=True)
            _widget(app.radio, "분석 범위").set_value("원문").run(timeout=60)
            _widget(app.button, "선택 논문 요약하기").click().run(timeout=900)
            if app.exception:
                raise AssertionError(f"원문 분석 UI 실행 실패: {app.exception[0].value}")
            fulltext_job = _wait_for_latest_job(work / "papers.sqlite", "analysis", 3600)
            app.run(timeout=60)
            print("[live] 원문 Map-Reduce 분석 완료", flush=True)

            # Streamlit 세션 종료와 같은 연결 닫기 뒤 새 연결로 재조회하여 재시작 지속성을 검사합니다.
            with AnalysisStore(work / "papers.sqlite") as reopened:
                rows = reopened.analysis_results(pdf_target["paper_id"])
                full_text = next((row for row in rows if row["analysis_scope"].startswith("full_text") and row["status"] == "completed"), None)
                if not full_text:
                    raise AssertionError("재접속 후 원문 분석 결과를 찾지 못했습니다.")
                result = {
                    "sources": sources,
                    "search_papers": len(papers),
                    "abstract_analyses": analysis_results,
                    "pdf_paper_title": pdf_target["title"],
                    "pdf_pages": len(parsed["pages"]),
                    "full_text_analysis": full_text["cache_key"],
                    "review_favorite_read_persisted": True,
                    "database_integrity": reopened.connection.execute("PRAGMA integrity_check").fetchone()[0],
                }
            print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
