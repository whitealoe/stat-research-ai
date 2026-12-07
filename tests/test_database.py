"""논문 DB의 식별·검색 이력·상태·관련성 중복 방지를 검사합니다."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from stat_research_ai.analysis.summarizer import AnalysisStore
from stat_research_ai.storage.database import DatabaseError, ResearchDatabase


class ResearchDatabaseTests(unittest.TestCase):
    def test_doi_and_title_duplicates_merge_without_merging_distinct_dois(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db = ResearchDatabase(Path(temp_dir) / "papers.sqlite")
            first = db.upsert_paper({"doi": "https://doi.org/10.1234/ABC", "title": "A Study", "abstract": "Text"})
            duplicate = db.upsert_paper({"doi": "doi: 10.1234/abc", "title": "A different display title"})
            title_only = db.upsert_paper({"title": "Bayesian Model"})
            upgraded = db.upsert_paper({"doi": "10.5/bayes", "title": "BAYESIAN-MODEL"})
            distinct = db.upsert_paper({"doi": "10.1234/other", "title": "A Study"})

            self.assertEqual(first, duplicate)
            self.assertEqual(title_only, upgraded)
            self.assertNotEqual(first, distinct)
            self.assertEqual(db.connection.execute("SELECT COUNT(*) FROM papers").fetchone()[0], 3)
            self.assertEqual(db.get_paper(first)["doi_norm"], "10.1234/abc")
            self.assertEqual(db.get_paper(title_only)["doi_norm"], "10.5/bayes")
            db.close()

    def test_search_history_reuses_papers_and_keeps_each_run(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db = ResearchDatabase(Path(temp_dir) / "papers.sqlite")
            query = {"keywords": ["survival"], "date_from": "2025-01-01"}
            first_run = db.start_search("OpenAlex", query)
            db.finish_search(
                first_run,
                [{"id": "https://openalex.org/W1", "doi": "10.1234/a", "title": "Paper A", "matched_keywords": ["survival"]}],
            )
            second_run = db.start_search("openalex", query)
            db.finish_search(
                second_run,
                [{"openalex_id": "https://openalex.org/W2", "doi": "https://doi.org/10.1234/A", "title": "Paper A", "matched_keywords": ["inference"]}],
            )

            self.assertEqual(db.connection.execute("SELECT COUNT(*) FROM papers").fetchone()[0], 1)
            self.assertEqual(db.connection.execute("SELECT COUNT(*) FROM search_runs").fetchone()[0], 2)
            self.assertEqual(db.connection.execute("SELECT COUNT(*) FROM search_results").fetchone()[0], 2)
            self.assertEqual(db.search_history()[0]["status"], "completed")
            self.assertEqual(db.search_results(second_run)[0]["matched_keywords"], ["inference"])
            db.close()

    def test_favorite_read_and_relevance_are_managed_and_filtered(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db = ResearchDatabase(Path(temp_dir) / "papers.sqlite")
            paper = {"doi": "10.2/example", "title": "Analysis paper"}
            paper_id = db.upsert_paper(paper)
            db.set_favorite(paper_id)
            db.set_read(paper_id)
            db.set_relevance(paper, 0.82, "qwen3:8b", "통계 방법론 관련성이 높음", "same-input")
            db.set_relevance(paper, 0.91, "qwen3:8b", "갱신된 설명", "same-input")

            saved = db.get_paper(paper_id)
            self.assertEqual((saved["is_favorite"], saved["is_read"]), (1, 1))
            self.assertEqual(saved["relevance_score"], 0.91)
            self.assertEqual(db.connection.execute("SELECT COUNT(*) FROM relevance_assessments").fetchone()[0], 1)
            self.assertEqual(db.relevance_history(paper_id)[0]["score"], 0.91)
            self.assertEqual(len(db.list_papers(favorite=True, read=True)), 1)
            with self.assertRaises(DatabaseError):
                db.set_relevance(paper, 1.1, "qwen3:8b")
            db.close()

    def test_analysis_store_migrates_existing_cache_rows_without_deleting_them(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "existing.sqlite"
            connection = sqlite3.connect(path)
            connection.execute(
                """CREATE TABLE paper_analyses (
                   cache_key TEXT PRIMARY KEY, paper_key TEXT NOT NULL, input_sha256 TEXT NOT NULL,
                   model TEXT NOT NULL, prompt_version TEXT NOT NULL, analysis_scope TEXT NOT NULL,
                   status TEXT NOT NULL, attempt_count INTEGER NOT NULL DEFAULT 0,
                   paper_json TEXT NOT NULL, analysis_json TEXT, last_error TEXT,
                   created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"""
            )
            connection.execute(
                """INSERT INTO paper_analyses VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    "old-cache-key", "doi:10.3/old", "input-hash", "qwen3:8b", "old-prompt", "abstract",
                    "completed", 1, json.dumps({"doi": "10.3/old", "title": "Existing paper"}),
                    json.dumps({"main_results": "기존 결과"}), None, "2026-01-01", "2026-01-02",
                ),
            )
            connection.commit()
            connection.close()

            store = AnalysisStore(path)
            row = store.connection.execute(
                "SELECT status, paper_id, analysis_role FROM paper_analyses WHERE cache_key='old-cache-key'"
            ).fetchone()
            self.assertEqual(row["status"], "completed")
            self.assertTrue(row["paper_id"])
            self.assertEqual(row["analysis_role"], "general_summary")
            self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM papers").fetchone()[0], 1)
            store.close()


if __name__ == "__main__":
    unittest.main()
