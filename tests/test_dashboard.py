"""대시보드 검색·모델 요약·보고서·화면 동작을 검사합니다."""

import json
import fcntl
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml
import pymupdf
from streamlit.testing.v1 import AppTest

from stat_research_ai.analysis.summarizer import AnalysisStore, load_config
from stat_research_ai.dashboard.reporting import build_csv_report, build_markdown_report
from stat_research_ai.dashboard.service import (
    DashboardError,
    benchmark_paper_models,
    make_search_config,
    parse_keywords,
    perform_search,
    retry_search_export,
    summarize_paper,
    serialized_ollama_call,
)
from stat_research_ai.dashboard.service import upload_paper_pdf
from stat_research_ai.dashboard.app import _validated_paper_url
from stat_research_ai.dashboard.app import _append_benchmark_results
from stat_research_ai.sources.openalex import OpenAlexError, SearchConfig
from stat_research_ai.storage.database import ResearchDatabase


def sample_analysis():
    return {
        "research_background": "확인 불가",
        "research_purpose": "사건 발생률을 비교한다.",
        "statistical_model": "확인 불가",
        "model_assumptions": ["확인 불가"],
        "estimation_method": "확인 불가",
        "main_equations": ["확인 불가"],
        "evaluation_metrics": ["확인 불가"],
        "main_results": "위험비를 비교했다.",
        "theoretical_properties": ["확인 불가"],
        "simulation_design": ["확인 불가"],
        "real_data_analysis": "확인 불가",
        "conclusions": "확인 불가",
        "limitations": "확인 불가",
        "future_research": "확인 불가",
        "unknown_information": [],
        "evidence": [{"field": "main_results", "quote": "We compare event rates."}],
    }


class FakeOllama:
    def __init__(self):
        self.calls = []

    def list(self):
        return SimpleNamespace(models=[SimpleNamespace(model="qwen3:8b", size=100)])

    def ps(self):
        return SimpleNamespace(models=[])

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            message=SimpleNamespace(content=json.dumps(sample_analysis(), ensure_ascii=False)),
            prompt_eval_count=10,
            eval_count=20,
            eval_duration=1_000_000_000,
            load_duration=1,
        )


class DashboardServiceTests(unittest.TestCase):
    def test_benchmark_service_reuses_existing_sequential_runner(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config = replace(load_config("config.yaml"), database_path=root / "db.sqlite")
            with AnalysisStore(root / "db.sqlite") as store:
                paper_id = store.upsert_paper({"title": "Benchmark source", "abstract": "Abstract text."})
                result = [{"model": "qwen3:8b", "status": "completed", "summary": sample_analysis()}]
                with patch("stat_research_ai.dashboard.service._benchmark_models", return_value=result) as runner:
                    rows = benchmark_paper_models(store, paper_id, config, ["qwen3:8b"], client=FakeOllama())
                self.assertEqual(rows, result)
                runner.assert_called_once()
                self.assertEqual(runner.call_args.args[0]["abstract"], "Abstract text.")
                self.assertEqual(runner.call_args.args[2], ["qwen3:8b"])

    def test_benchmark_jsonl_is_idempotent_and_corruption_is_reported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "benchmark.jsonl"
            first = {"paper_id": "p1", "model": "qwen3:8b", "input_sha256": "abc", "status": "completed"}
            _append_benchmark_results(path, [first])
            _append_benchmark_results(path, [{**first, "status": "retried"}])
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "retried")
            path.write_text("{broken json\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "손상"):
                _append_benchmark_results(path, [first])

    def test_ollama_call_slot_rejects_overlapping_session_call(self):
        with serialized_ollama_call():
            with self.assertRaisesRegex(DashboardError, "다른 세션"):
                with serialized_ollama_call(wait_seconds=0):
                    self.fail("잠금 중인 두 번째 모델 호출은 실행되면 안 됩니다")

    def test_ollama_call_slot_rejects_another_process_lock(self):
        lock_path = Path(tempfile.gettempdir()) / f"statresearch-ollama-{os.getuid()}.lock"
        with lock_path.open("a", encoding="utf-8") as other_process:
            fcntl.flock(other_process.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                with self.assertRaisesRegex(DashboardError, "다른 StatResearch AI 프로세스"):
                    with serialized_ollama_call(wait_seconds=0.02):
                        self.fail("다른 프로세스의 잠금 중 모델 호출은 실행되면 안 됩니다")
            finally:
                fcntl.flock(other_process.fileno(), fcntl.LOCK_UN)

    def test_full_text_analysis_uses_parsed_pdf_and_keeps_scope_separate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            db_path = root / "db.sqlite"
            config = replace(load_config("config.yaml"), database_path=db_path, model="qwen3:8b")
            with AnalysisStore(db_path) as store:
                paper_id = store.upsert_paper({"doi": "10.1234/fulltext", "title": "PDF test",
                                               "abstract": "We compare event rates."})
                document = pymupdf.open()
                page = document.new_page()
                page.insert_text((50, 100), "Introduction")
                page.insert_text((50, 130), "We compare event rates.")
                pdf_bytes = document.tobytes()
                document.close()
                record = upload_paper_pdf(store, paper_id, pdf_bytes, "public.pdf", "application/pdf",
                                          {"storage_path": str(root / "pdf")})
                self.assertEqual(record["status"], "parsed")
                abstract_result = summarize_paper(store, paper_id, config, "qwen3:8b", client=FakeOllama(), scope="abstract")
                result = summarize_paper(store, paper_id, config, "qwen3:8b", client=FakeOllama(), scope="full_text")
                self.assertEqual(result["analysis_scope"], "full_text")
                self.assertEqual(abstract_result["analysis_scope"], "abstract")
                self.assertTrue(any(item.get("page_start") == 1 for item in result["analysis"]["evidence"]))
                self.assertEqual(len(store.analysis_results(paper_id)), 2)

    def test_export_failure_keeps_search_complete_and_can_be_retried_from_database(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config = SearchConfig(
                keywords=("survival",), date_from=date(2025, 1, 1), date_to=date(2025, 12, 31),
                max_results=5, timeout_seconds=10, max_retries=1, output_csv=root / "ignored.csv",
            )
            paper = {"id": "https://openalex.org/W1", "doi": "10.1234/retry", "title": "Retry paper",
                     "abstract_inverted_index": {"Study": [0], "text.": [1]}, "matched_keywords": ["survival"]}
            with ResearchDatabase(root / "db.sqlite") as db:
                with patch("stat_research_ai.dashboard.service.search_papers", return_value=[paper]), \
                     patch("stat_research_ai.sources.openalex.save_csv", side_effect=OSError("disk full")), \
                     self.assertRaises(DashboardError):
                    perform_search(config, db)
                run = db.search_history()[0]
                self.assertEqual(run["status"], "completed")
                self.assertEqual(run["export_status"], "failed")
                output = root / "retry.csv"
                count = retry_search_export(db, run["search_run_id"], output)
                self.assertEqual(count, 1)
                self.assertTrue(output.exists())
                refreshed = db.get_search(run["search_run_id"])
                self.assertEqual(refreshed["status"], "completed")
                self.assertEqual(refreshed["export_status"], "completed")

    def test_external_paper_url_only_allows_safe_web_schemes(self):
        self.assertEqual(_validated_paper_url("https://example.org/article"), ("https://example.org/article", "example.org"))
        self.assertEqual(_validated_paper_url("javascript:alert(1)"), None)
        self.assertEqual(_validated_paper_url("https://user@example.org/"), None)

    def test_keywords_and_search_form_values_are_validated(self):
        self.assertEqual(parse_keywords("Survival Analysis\nBayesian, Survival Analysis"), ("Survival Analysis", "Bayesian"))
        base = SearchConfig(
            keywords=("old",),
            date_from=date(2025, 1, 1),
            date_to=date(2025, 12, 31),
            max_results=10,
            timeout_seconds=10,
            max_retries=1,
            output_csv=Path("papers.csv"),
        )
        selected = make_search_config(base, "Cox regression", date(2025, 2, 1), date(2025, 5, 1), 25)
        self.assertEqual(selected.keywords, ("Cox regression",))
        self.assertEqual(selected.max_results, 25)
        with self.assertRaises(DashboardError):
            make_search_config(base, "", date(2025, 5, 1), date(2025, 2, 1), 25)

    def test_dashboard_search_uses_openalex_and_persists_run_and_csv(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "papers.csv"
            config = SearchConfig(
                keywords=("survival",),
                date_from=date(2025, 1, 1),
                date_to=date(2025, 12, 31),
                max_results=5,
                timeout_seconds=10,
                max_retries=1,
                output_csv=output,
            )
            paper = {
                "id": "https://openalex.org/W1",
                "doi": "10.1234/example",
                "title": "A survival paper",
                "abstract": "We study survival outcomes.",
                "matched_keywords": ["survival"],
            }
            with ResearchDatabase(Path(temp_dir) / "db.sqlite") as db:
                with patch("stat_research_ai.dashboard.service.search_papers", return_value=[paper]) as search:
                    run_id, count = perform_search(config, db)
                self.assertEqual((count, len(search.call_args.args)), (1, 1))
                self.assertTrue(output.exists())
                self.assertEqual(db.search_history()[0]["search_run_id"], run_id)
                self.assertEqual(db.search_results(run_id)[0]["title"], "A survival paper")

    def test_failed_dashboard_search_is_kept_in_history(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = SearchConfig(
                keywords=("survival",), date_from=date(2025, 1, 1), date_to=date(2025, 12, 31),
                max_results=5, timeout_seconds=10, max_retries=1, output_csv=Path(temp_dir) / "papers.csv",
            )
            with ResearchDatabase(Path(temp_dir) / "db.sqlite") as db:
                with patch(
                    "stat_research_ai.dashboard.service.search_papers",
                    side_effect=OpenAlexError("offline"),
                ), self.assertRaises(DashboardError):
                    perform_search(config, db)
                self.assertEqual(db.search_history()[0]["status"], "failed")
                self.assertEqual(db.search_history()[0]["error"], "offline")

    def test_summary_selection_and_report_exports(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "db.sqlite"
            config = replace(load_config("config.yaml"), database_path=db_path, model="qwen3:8b")
            with ResearchDatabase(db_path) as papers_db:
                paper_id = papers_db.upsert_paper(
                    {"doi": "10.1234/summary", "title": "Survival paper", "abstract": "We compare event rates."}
                )
            with AnalysisStore(db_path) as store:
                fake = FakeOllama()
                result = summarize_paper(store, paper_id, config, "qwen3:8b", client=fake)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(fake.calls[0]["model"], "qwen3:8b")
                paper = store.get_paper(paper_id)
                analyses = {paper_id: store.analysis_results(paper_id)}
                markdown = build_markdown_report([paper], analyses)
                csv_text = build_csv_report([paper], analyses)
                self.assertIn("## 1. Survival paper", markdown)
                self.assertIn("연구 목적", markdown)
                self.assertIn("10.1234/summary", csv_text)
                self.assertIn("위험비를 비교했다.", csv_text)

    def test_streamlit_app_renders_paper_detail_and_persists_favorite_click(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config_path = root / "config.yaml"
            config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
            config["database"]["path"] = str(root / "dashboard.sqlite")
            config["openalex"]["output_csv"] = str(root / "papers.csv")
            config_path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
            with ResearchDatabase(root / "dashboard.sqlite") as db:
                paper_id = db.upsert_paper({"doi": "10.1234/ui", "title": "Dashboard test paper", "abstract": "A test abstract."})
            with AnalysisStore(root / "dashboard.sqlite") as store:
                paper = store.get_paper(paper_id)
                store.start("ui-analysis", "doi:10.1234/ui", "ui-input-hash", "qwen3:8b", "abstract", paper)
                store.complete("ui-analysis", sample_analysis())

            with patch.dict(os.environ, {"STATRESEARCH_CONFIG": str(config_path)}):
                app_path = Path("src/stat_research_ai/dashboard/app.py").resolve()
                app = AppTest.from_file(str(app_path)).run(timeout=20)
                self.assertFalse(app.exception)
                self.assertTrue(any(element.value == "📚 StatResearch AI" for element in app.title))
                next(element for element in app.radio if element.label == "메뉴").set_value("논문 보관함").run(timeout=20)
                self.assertFalse(app.exception)
                self.assertTrue(any(element.label == "선택 논문 요약하기" for element in app.button))
                self.assertTrue(any("AI 생성 초안" in str(element.value) for element in app.warning))
                _widget = next(element for element in app.text_input if element.label == "제목 또는 초록 검색")
                _widget.set_value("Dashboard").run(timeout=20)
                self.assertFalse(app.exception)
                self.assertEqual(len(next(element for element in app.selectbox if element.label == "상세 정보를 볼 논문").options), 1)
                next(element for element in app.selectbox if element.label == "정렬 기준").set_value("제목").run(timeout=20)
                self.assertFalse(app.exception)
                review_button = next(element for element in app.button if element.label == "검토 완료")
                review_button.click().run(timeout=20)
                self.assertFalse(app.exception)
                favorite_button = next(element for element in app.button if element.label == "☆ 즐겨찾기 추가")
                favorite_button.click().run(timeout=20)
                self.assertFalse(app.exception)

            with ResearchDatabase(root / "dashboard.sqlite") as db:
                self.assertEqual(db.get_paper(paper_id)["is_favorite"], 1)
                self.assertEqual(db.analysis_results(paper_id)[0]["review_status"], "reviewed")

    def test_menu_navigation_preserves_search_context_and_settings_after_restart(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config_path = root / "config.yaml"
            config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
            config["database"]["path"] = str(root / "dashboard.sqlite")
            config_path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
            with ResearchDatabase(root / "dashboard.sqlite") as database:
                paper_id = database.upsert_paper({"doi": "10.1234/navigation", "title": "Navigation paper", "abstract": "Cox regression."})

            app_path = Path("src/stat_research_ai/dashboard/app.py").resolve()
            with patch.dict(os.environ, {"STATRESEARCH_CONFIG": str(config_path)}):
                app = AppTest.from_file(str(app_path)).run(timeout=20)
                next(element for element in app.radio if element.label == "메뉴").set_value("논문 검색").run(timeout=20)
                search_box = next(element for element in app.text_area if element.label == "관심 분야 및 검색 키워드")
                search_box.set_value("Cox regression").run(timeout=20)
                next(element for element in app.radio if element.label == "메뉴").set_value("대시보드").run(timeout=20)
                next(element for element in app.radio if element.label == "메뉴").set_value("논문 검색").run(timeout=20)
                self.assertEqual(next(element for element in app.text_area if element.label == "관심 분야 및 검색 키워드").value,
                                 "Cox regression")

                next(element for element in app.radio if element.label == "메뉴").set_value("논문 보관함").run(timeout=20)
                next(element for element in app.selectbox if element.label == "상세 정보를 볼 논문").set_value(paper_id).run(timeout=20)
                next(element for element in app.button if element.label == "AI 분석 열기").click().run(timeout=20)
                self.assertEqual(next(element for element in app.radio if element.label == "메뉴").value, "AI 분석")
                self.assertEqual(next(element for element in app.selectbox if element.label == "분석 대상 논문").value, paper_id)

                next(element for element in app.radio if element.label == "메뉴").set_value("환경 설정").run(timeout=20)
                next(element for element in app.text_area if element.label == "기본 검색 키워드 (한 줄에 하나씩)").set_value("Bayesian Statistics")
                next(element for element in app.selectbox if element.label == "기본 요약 모델").set_value("qwen3:8b")
                next(element for element in app.get("form_submit_button") if element.label == "대시보드 기본값 저장").click().run(timeout=20)
                self.assertFalse(app.exception)
                preference_path = root / "dashboard_preferences.json"
                saved = json.loads(preference_path.read_text(encoding="utf-8"))
                self.assertEqual(saved["keywords"], "Bayesian Statistics")
                self.assertEqual(saved["default_model"], "qwen3:8b")
                self.assertEqual(next(element for element in app.selectbox if element.label == "요약 모델").value,
                                 "qwen3:8b")

                restarted = AppTest.from_file(str(app_path)).run(timeout=20)
                next(element for element in restarted.radio if element.label == "메뉴").set_value("환경 설정").run(timeout=20)
                self.assertEqual(next(element for element in restarted.text_area if element.label == "기본 검색 키워드 (한 줄에 하나씩)").value,
                                 "Bayesian Statistics")
                self.assertEqual(next(element for element in restarted.selectbox if element.label == "기본 요약 모델").value,
                                 "qwen3:8b")
                with ResearchDatabase(root / "dashboard.sqlite") as reopened:
                    self.assertEqual(reopened.get_paper(paper_id)["title"], "Navigation paper")

    def test_all_eight_menu_pages_render_without_placeholder_metrics(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
            config["database"]["path"] = str(root / "dashboard.sqlite")
            config_path = root / "config.yaml"
            config_path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
            with patch.dict(os.environ, {"STATRESEARCH_CONFIG": str(config_path)}):
                app = AppTest.from_file(str(Path("src/stat_research_ai/dashboard/app.py").resolve())).run(timeout=20)
                self.assertFalse(app.exception)
                for menu in ("대시보드", "논문 검색", "논문 보관함", "AI 분석", "분석 검토", "모델 평가", "작업 관리", "환경 설정"):
                    next(item for item in app.radio if item.label == "메뉴").set_value(menu).run(timeout=20)
                    self.assertFalse(app.exception, f"메뉴 화면 오류: {menu}")
                    self.assertTrue(any(item.value == menu for item in app.header), f"화면 제목 없음: {menu}")

    def test_model_evaluation_ui_shows_verified_gold_gate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
            config["database"]["path"] = str(root / "dashboard.sqlite")
            config_path = root / "config.yaml"
            config_path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
            with ResearchDatabase(root / "dashboard.sqlite") as db:
                db.upsert_paper({"doi": "10.1234/gold-ui", "title": "Gold UI paper", "abstract": "Abstract."})
            with patch.dict(os.environ, {"STATRESEARCH_CONFIG": str(config_path)}):
                app = AppTest.from_file(str(Path("src/stat_research_ai/dashboard/app.py").resolve())).run(timeout=20)
                next(item for item in app.radio if item.label == "메뉴").set_value("모델 평가").run(timeout=20)
                self.assertFalse(app.exception)
                next(item for item in app.selectbox if item.label == "데이터 분할").set_value("evaluation").run(timeout=20)
                self.assertTrue(any("평가 불가" in str(item.value) for item in app.warning))
                self.assertTrue(any(item.label == "골드셋 버전 저장" for item in app.get("form_submit_button")))
                self.assertTrue(any(item.label == "선택 모델 벤치마크 작업 등록" and item.disabled for item in app.button))
                self.assertFalse(next(item for item in app.checkbox if item.label.startswith("입력한 필드")).value)


if __name__ == "__main__":
    unittest.main()
