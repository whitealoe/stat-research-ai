"""OpenAlex 검색 모듈의 설정·정규화·오류 처리를 검사합니다."""

import csv
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import requests
import yaml

from stat_research_ai.sources.openalex import (
    OpenAlexClient,
    OpenAlexError,
    SearchConfig,
    deduplicate_works,
    load_config,
    main,
    normalize_doi,
    normalize_title,
    reconstruct_abstract,
    save_csv,
    search_papers,
)


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text="", headers=None):
        self.status_code = status_code
        self._payload = payload or {"results": []}
        self.text = text
        self.headers = headers or {}

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class OpenAlexTests(unittest.TestCase):
    def test_csv_failure_does_not_rewrite_completed_search_as_failed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            db_path = root / "papers.sqlite"
            config_path = root / "config.yaml"
            config_path.write_text(yaml.safe_dump({
                "openalex": {"keywords": ["survival"], "date_from": "2025-01-01",
                             "date_to": "2025-12-31", "max_results": 5,
                             "output_csv": str(root / "papers.csv")},
                "database": {"path": str(db_path)},
            }), encoding="utf-8")
            paper = {"id": "https://openalex.org/W1", "doi": "10.1234/export", "title": "Export paper",
                     "abstract_inverted_index": {"Text": [0]}, "matched_keywords": ["survival"]}
            with patch("stat_research_ai.sources.openalex.search_papers", return_value=[paper]), \
                 patch("stat_research_ai.sources.openalex.save_csv", side_effect=OSError("disk full")):
                self.assertEqual(main(["--config", str(config_path)]), 1)
            from stat_research_ai.storage.database import ResearchDatabase
            with ResearchDatabase(db_path) as db:
                run = db.search_history()[0]
                self.assertEqual(run["status"], "completed")
                self.assertEqual(run["result_count"], 1)
                self.assertEqual(run["export_status"], "failed")
                self.assertEqual(len(db.search_results(run["search_run_id"])), 1)

    def test_main_persists_search_history_and_papers_to_configured_database(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            database_path = root / "research.sqlite"
            config_path = root / "config.yaml"
            config_path.write_text(
                yaml.safe_dump(
                    {
                        "openalex": {
                            "keywords": ["survival analysis"],
                            "date_from": "2025-01-01",
                            "date_to": "2025-12-31",
                            "max_results": 5,
                            "output_csv": str(root / "papers.csv"),
                        },
                        "database": {"path": str(database_path)},
                    }
                ),
                encoding="utf-8",
            )
            records = [
                {
                    "id": "https://openalex.org/W1",
                    "doi": "https://doi.org/10.1234/example",
                    "title": "A survival paper",
                    "authorships": [{"author": {"display_name": "Jane Doe"}}],
                    "abstract_inverted_index": {"A": [0], "paper.": [1]},
                    "primary_location": {"source": {"display_name": "Journal of Tests"}},
                    "best_oa_location": {"landing_page_url": "https://example.org/paper", "pdf_url": "https://example.org/paper.pdf"},
                    "matched_keywords": ["survival analysis"],
                }
            ]
            with patch("stat_research_ai.sources.openalex.search_papers", return_value=records), patch(
                "stat_research_ai.sources.openalex.save_csv", return_value=1
            ):
                self.assertEqual(main(["--config", str(config_path)]), 0)
            with patch(
                "stat_research_ai.sources.openalex.search_papers",
                side_effect=OpenAlexError("temporary API failure"),
            ):
                self.assertEqual(main(["--config", str(config_path)]), 1)

            from stat_research_ai.storage.database import ResearchDatabase

            db = ResearchDatabase(database_path)
            history = db.search_history()
            self.assertEqual(history[0]["source"], "openalex")
            self.assertEqual(history[0]["status"], "failed")
            self.assertEqual(history[0]["error"], "temporary API failure")
            self.assertEqual(history[1]["status"], "completed")
            self.assertEqual(len(db.search_results(history[1]["search_run_id"])), 1)
            self.assertEqual(db.connection.execute("SELECT COUNT(*) FROM papers").fetchone()[0], 1)
            saved_paper = db.search_results(history[1]["search_run_id"])[0]
            self.assertEqual(saved_paper["source"], "openalex")
            self.assertEqual(saved_paper["authors"], "Jane Doe")
            self.assertEqual(saved_paper["abstract"], "A paper.")
            self.assertEqual(saved_paper["journal"], "Journal of Tests")
            self.assertEqual(saved_paper["pdf_url"], "https://example.org/paper.pdf")
            db.close()

    def test_load_config_and_validate_dates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.yaml"
            path.write_text(
                yaml.safe_dump(
                    {
                        "openalex": {
                            "keywords": [" Survival Analysis ", "Survival Analysis"],
                            "date_from": "2025-01-01",
                            "date_to": "2025-12-31",
                            "max_results": 15,
                            "output_csv": "out.csv",
                        }
                    }
                ),
                encoding="utf-8",
            )
            config = load_config(path)
            self.assertEqual(config.keywords, ("Survival Analysis",))
            self.assertEqual(config.max_results, 15)
            self.assertEqual(config.date_from, date(2025, 1, 1))

            path.write_text(
                "openalex:\n  keywords: [test]\n  date_from: '2026-01-01'\n"
                "  date_to: '2025-01-01'\n  max_results: 1\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(OpenAlexError, "늦을 수 없습니다"):
                load_config(path)

    def test_normalize_doi_and_title(self):
        self.assertEqual(normalize_doi("https://doi.org/10.1234/ABC.1"), "10.1234/abc.1")
        self.assertEqual(normalize_doi("doi: 10.1234/ABC.1"), "10.1234/abc.1")
        self.assertEqual(normalize_title("Cox-Model: A TEST!"), "cox model a test")

    def test_deduplicate_prefers_doi_and_falls_back_to_title(self):
        records = [
            {"doi": "https://doi.org/10.1/ABC", "title": "First", "matched_keywords": ["survival"]},
            {"doi": "10.1/abc", "title": "A better title", "matched_keywords": ["cox"]},
            {"doi": None, "title": "Bayesian MODEL", "matched_keywords": ["bayesian"]},
            {"doi": "", "title": "bayesian-model", "matched_keywords": ["inference"]},
        ]
        unique = deduplicate_works(records)
        self.assertEqual(len(unique), 2)
        self.assertEqual(unique[0]["matched_keywords"], ["survival", "cox"])
        self.assertEqual(unique[1]["matched_keywords"], ["bayesian", "inference"])

    def test_deduplicate_matches_doi_and_no_doi_by_title_but_keeps_distinct_dois(self):
        records = [
            {"doi": "10.1/one", "title": "Same title", "matched_keywords": ["first"]},
            {"doi": "", "title": "SAME TITLE!", "matched_keywords": ["second"]},
            {"doi": "10.1/two", "title": "Same title", "matched_keywords": ["third"]},
        ]
        unique = deduplicate_works(records)
        self.assertEqual(len(unique), 2)
        self.assertEqual(unique[0]["matched_keywords"], ["first", "second"])

    def test_reconstruct_abstract_from_positions(self):
        index = {"World": [1], "Hello": [0], "again.": [2]}
        self.assertEqual(reconstruct_abstract(index), "Hello World again.")
        self.assertEqual(reconstruct_abstract(None), "")

    def test_retries_rate_limit_then_returns_json(self):
        session = FakeSession(
            [
                FakeResponse(429, text="slow down", headers={"Retry-After": "0"}),
                FakeResponse(200, {"results": [{"id": "W1"}]}),
            ]
        )
        client = OpenAlexClient(max_retries=1, session=session)
        with patch("stat_research_ai.sources.openalex.time.sleep") as sleep:
            payload = client._get_json({"search": "survival"})
        self.assertEqual(payload["results"][0]["id"], "W1")
        self.assertEqual(len(session.calls), 2)
        sleep.assert_called_once_with(0.0)

    def test_search_request_contains_date_and_article_type_filters(self):
        session = FakeSession([FakeResponse(200, {"results": []})])
        client = OpenAlexClient(session=session)
        client.fetch_keyword("survival analysis", date(2025, 1, 1), date(2025, 12, 31), 5)
        params = session.calls[0][1]["params"]
        self.assertEqual(params["search.title_abstract_keywords"], "survival analysis")
        self.assertIn("from_publication_date:2025-01-01", params["filter"])
        self.assertIn("to_publication_date:2025-12-31", params["filter"])
        self.assertIn("type:article|preprint", params["filter"])

    def test_incomplete_timeout_response_is_retried_then_reported(self):
        session = FakeSession(
            [
                FakeResponse(200, {"meta": {"timed_out": True}, "results": []}),
                FakeResponse(200, {"meta": {"timed_out": True}, "results": []}),
            ]
        )
        client = OpenAlexClient(max_retries=1, session=session)
        with patch("stat_research_ai.sources.openalex.time.sleep"):
            with self.assertRaisesRegex(OpenAlexError, "불완전"):
                client._get_json({})
        self.assertEqual(len(session.calls), 2)

    def test_network_error_retries_then_reports_failure(self):
        session = FakeSession([requests.Timeout("timeout"), requests.Timeout("timeout")])
        client = OpenAlexClient(max_retries=1, session=session)
        with patch("stat_research_ai.sources.openalex.time.sleep"):
            with self.assertRaisesRegex(OpenAlexError, "네트워크 요청"):
                client._get_json({"search": "survival"})
        self.assertEqual(len(session.calls), 2)

    def test_non_retryable_http_error_is_reported(self):
        session = FakeSession([FakeResponse(400, text="bad query")])
        client = OpenAlexClient(max_retries=3, session=session)
        with self.assertRaisesRegex(OpenAlexError, "HTTP 400"):
            client._get_json({"search": "bad"})
        self.assertEqual(len(session.calls), 1)

    def test_bad_response_shape_is_reported(self):
        session = FakeSession([FakeResponse(200, {"unexpected": []})])
        client = OpenAlexClient(session=session)
        with self.assertRaisesRegex(OpenAlexError, "results 목록"):
            client._get_json({})

    def test_search_interleaves_keywords_and_deduplicates(self):
        class StubClient:
            def fetch_keyword(self, keyword, date_from, date_to, limit):
                if keyword == "survival":
                    return [
                        {"doi": "10.1/a", "title": "Paper A", "matched_keywords": [keyword]},
                        {"title": "Paper B", "matched_keywords": [keyword]},
                    ]
                return [
                    {"doi": "10.1/a", "title": "Paper A", "matched_keywords": [keyword]},
                    {"title": "Paper C", "matched_keywords": [keyword]},
                ]

        config = SearchConfig(
            keywords=("survival", "bayesian"),
            date_from=date(2025, 1, 1),
            date_to=date(2025, 12, 31),
            max_results=3,
            timeout_seconds=10,
            max_retries=0,
            output_csv=Path("out.csv"),
        )
        works = search_papers(config, client=StubClient())
        self.assertEqual([item["title"] for item in works], ["Paper A", "Paper B", "Paper C"])
        self.assertEqual(works[0]["matched_keywords"], ["survival", "bayesian"])

    def test_save_csv_writes_utf8_korean_and_expected_header(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "papers.csv"
            count = save_csv(
                [{"id": "https://openalex.org/W1", "title": "베이지안 생존 분석", "matched_keywords": ["bayesian"]}],
                path,
            )
            self.assertEqual(count, 1)
            with path.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["title"], "베이지안 생존 분석")
            self.assertEqual(rows[0]["matched_keywords"], "bayesian")


if __name__ == "__main__":
    unittest.main()
