"""대시보드 검색·모델 요약·보고서·화면 동작을 검사합니다."""

import json
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml
from streamlit.testing.v1 import AppTest

from stat_research_ai.analysis.summarizer import AnalysisStore, load_config
from stat_research_ai.dashboard.reporting import build_csv_report, build_markdown_report
from stat_research_ai.dashboard.service import (
    DashboardError,
    make_search_config,
    parse_keywords,
    perform_search,
    summarize_paper,
)
from stat_research_ai.sources.openalex import OpenAlexError, SearchConfig
from stat_research_ai.storage.database import ResearchDatabase


def sample_analysis():
    return {
        "research_purpose": "사건 발생률을 비교한다.",
        "statistical_model": "확인 불가",
        "model_assumptions": ["확인 불가"],
        "estimation_method": "확인 불가",
        "main_equations": ["확인 불가"],
        "evaluation_metrics": ["확인 불가"],
        "main_results": "위험비를 비교했다.",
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

            with patch.dict(os.environ, {"STATRESEARCH_CONFIG": str(config_path)}):
                app_path = Path("src/stat_research_ai/dashboard/app.py").resolve()
                app = AppTest.from_file(str(app_path)).run(timeout=20)
                self.assertFalse(app.exception)
                self.assertTrue(any(element.value == "📚 StatResearch AI" for element in app.title))
                self.assertTrue(any(element.label == "선택 논문 요약하기" for element in app.button))
                favorite_button = next(element for element in app.button if element.label == "☆ 즐겨찾기 추가")
                favorite_button.click().run(timeout=20)
                self.assertFalse(app.exception)

            with ResearchDatabase(root / "dashboard.sqlite") as db:
                self.assertEqual(db.get_paper(paper_id)["is_favorite"], 1)


if __name__ == "__main__":
    unittest.main()
