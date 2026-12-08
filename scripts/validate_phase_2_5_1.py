"""Phase 2.5.1 격리 검증: C 업로드 분석 및 백업 복원.

실제 Ollama 호출이 필요하며 기본 DB/설정/PDF 저장소는 사용하지 않습니다.
종료 코드는 실패 시 0이 아니므로 harness 결과를 자동 판정할 수 있습니다.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import yaml
from streamlit.testing.v1 import AppTest

from stat_research_ai.analysis.summarizer import AnalysisStore
from stat_research_ai.dashboard.jobs import JobQueue
from stat_research_ai.pdf.repository import PDFRepository


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src/stat_research_ai/dashboard/app.py"
PDF = ROOT / "data/pdf/585be1be6b30bf68f2c9394851c308e458bc5b5190643b3237a5b56e7ac1aa32.pdf"


def widget(elements, label):
    return next(element for element in elements if element.label == label)


def wait_job(db_path: Path, job_type: str, timeout: int = 3600) -> dict:
    """작업 큐 상태를 종료까지 polling하고 실패 상태를 harness 실패로 전달합니다."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with JobQueue(db_path) as queue:
            jobs = [job for job in queue.list_jobs(100) if job["job_type"] == job_type]
        if jobs:
            job = jobs[0]
            print(f"[queue] {job_type}={job['status']} {job['completed_items']}/{job['total_items']}", flush=True)
            if job["status"] == "completed":
                if job["failed_items"]:
                    raise RuntimeError(f"작업은 완료 상태이나 실패 항목이 있습니다: {job['items']}")
                return job
            if job["status"] in {"failed", "cancelled"}:
                raise RuntimeError(f"작업 실패: {job}")
        time.sleep(1)
    raise TimeoutError(f"{job_type} 작업이 {timeout}초 내 완료되지 않았습니다.")


def run_upload_scenario(work: Path) -> dict:
    """실제 공개 PDF를 Streamlit 업로더로 넣고 Ollama 원문 분석까지 검사합니다."""
    raw = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    raw["database"]["path"] = str(work / "upload.sqlite")
    raw["pdf"]["storage_path"] = str(work / "uploaded-pdf")
    raw["summarizer"]["model_roles"]["deep_analysis"] = "qwen3:8b"
    raw["summarizer"]["model_roles"]["general_summary"] = "qwen3:8b"
    config_path = work / "upload.yaml"
    config_path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
    db_path = work / "upload.sqlite"
    with AnalysisStore(db_path) as store:
        paper_id = store.upsert_paper({
            "title": "Deep Recurrent Survival Analysis",
            "abstract": "A recurrent neural network method for survival analysis.",
            "landing_page_url": "https://arxiv.org/abs/1809.02403",
            "source_metadata": {"arxiv": {"arxiv_id": "1809.02403"}},
        })

    previous = os.environ.get("STATRESEARCH_CONFIG")
    os.environ["STATRESEARCH_CONFIG"] = str(config_path)
    try:
        app = AppTest.from_file(str(APP)).run(timeout=120)
        if app.exception:
            raise RuntimeError(f"Streamlit 초기화 실패: {app.exception[0].value}")
        widget(app.radio, "메뉴").set_value("논문 보관함").run(timeout=60)
        widget(app.selectbox, "상세 정보를 볼 논문").set_value(paper_id).run(timeout=60)
        uploader = widget(app.file_uploader, "공개 논문 PDF 직접 선택")
        uploader.set_value((PDF.name, PDF.read_bytes(), "application/pdf")).run(timeout=60)
        widget(app.button, "선택 PDF 검증·파싱").click().run(timeout=120)
        if app.exception:
            raise RuntimeError(f"PDF 업로드 UI 예외: {app.exception[0].value}")
        with AnalysisStore(db_path) as store:
            parsed = PDFRepository(store).parsed(paper_id)
            if not parsed or parsed.get("page_count", 0) < 1:
                raise AssertionError("업로드 PDF 페이지 파싱 결과가 DB에 없습니다.")
        widget(app.radio, "분석 범위").set_value("원문").run(timeout=60)
        widget(app.button, "선택 논문 요약하기").click().run(timeout=60)
        if app.exception:
            raise RuntimeError(f"원문 분석 작업 등록 UI 예외: {app.exception[0].value}")
        job = wait_job(db_path, "analysis")
        app.run(timeout=60)
        with AnalysisStore(db_path) as store:
            rows = store.analysis_results(paper_id)
            result = next((row for row in rows if row["analysis_scope"].startswith("full_text") and row["status"] == "completed"), None)
            if not result:
                raise AssertionError("완료된 원문 분석 결과가 DB에 없습니다.")
            integrity = store.connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise AssertionError(f"SQLite integrity_check={integrity}")
            evidence_pages = sorted({ev.get("page_start") for ev in result["analysis"].get("evidence", []) if ev.get("page_start")})
            output = {"status": "PASS", "job_id": job["job_id"], "paper_id": paper_id,
                      "pdf_pages": parsed["page_count"], "analysis_scope": result["analysis_scope"],
                      "model": result["model"], "evidence_pages": evidence_pages,
                      "sqlite_integrity": integrity}
        print(json.dumps(output, ensure_ascii=False, indent=2), flush=True)
        return output
    finally:
        if previous is None:
            os.environ.pop("STATRESEARCH_CONFIG", None)
        else:
            os.environ["STATRESEARCH_CONFIG"] = previous


def verify_backup_restore(work: Path) -> dict:
    """기존 백업을 보존하고 사본만 복원해 무결성과 대시보드 조회를 검사합니다."""
    backup = ROOT / "data/backups/papers_before_phase_2_4_4_20261207.db"
    with AnalysisStore(backup) as source:
        integrity = source.connection.execute("PRAGMA integrity_check").fetchone()[0]
        paper_count = source.connection.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
        analysis_count = source.connection.execute("SELECT COUNT(*) FROM paper_analyses").fetchone()[0]
        sample = source.list_papers(limit=1)
    if integrity != "ok" or not paper_count or not sample:
        raise AssertionError("기존 백업 integrity 또는 논문 조회 실패")
    restored = work / "restored.sqlite"
    shutil.copy2(backup, restored)
    with AnalysisStore(restored) as database:
        restored_integrity = database.connection.execute("PRAGMA integrity_check").fetchone()[0]
        restored_papers = database.list_papers(limit=5)
        if restored_integrity != "ok" or not restored_papers:
            raise AssertionError("복원 DB 조회/무결성 실패")
    raw = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    raw["database"]["path"] = str(restored)
    dashboard_config = work / "restored-dashboard.yaml"
    dashboard_config.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
    previous = os.environ.get("STATRESEARCH_CONFIG")
    os.environ["STATRESEARCH_CONFIG"] = str(dashboard_config)
    try:
        app = AppTest.from_file(str(APP)).run(timeout=120)
        if app.exception:
            raise AssertionError(f"복원 DB 대시보드 시작 실패: {app.exception[0].value}")
        metrics = {metric.label: metric.value for metric in app.get("metric")}
        if str(metrics.get("저장 논문")) != str(paper_count):
            raise AssertionError(f"복원 DB의 논문 수가 대시보드에 표시되지 않습니다: {metrics}")
    finally:
        if previous is None:
            os.environ.pop("STATRESEARCH_CONFIG", None)
        else:
            os.environ["STATRESEARCH_CONFIG"] = previous
    output = {"status": "PASS", "backup": str(backup), "restored_copy": str(restored),
              "backup_integrity": integrity, "restored_integrity": restored_integrity,
              "backup_papers": paper_count, "backup_analyses": analysis_count,
              "dashboard_query_rows": len(restored_papers)}
    print(json.dumps(output, ensure_ascii=False, indent=2), flush=True)
    return output


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="statresearch-phase251-") as directory:
        work = Path(directory)
        verify_backup_restore(work)
        run_upload_scenario(work)
    print("PHASE_2_5_1_CLEAN_EXIT=0", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"PHASE_2_5_1_FAILED={type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1)
