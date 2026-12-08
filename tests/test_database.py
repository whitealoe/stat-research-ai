"""논문 DB의 식별·검색 이력·상태·관련성 중복 방지를 검사합니다."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from stat_research_ai.analysis.summarizer import AnalysisStore, read_papers_database
from stat_research_ai.storage.database import DatabaseError, ResearchDatabase


class ResearchDatabaseTests(unittest.TestCase):
    def test_database_is_the_default_paper_input_source(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = AnalysisStore(Path(temp_dir) / "papers.sqlite")
            store.upsert_paper({"doi": "10.55/one", "title": "One", "abstract": "A"})
            store.upsert_paper({"doi": "10.55/two", "title": "Two", "abstract": "B"})
            loaded = read_papers_database(store)
            self.assertEqual({paper["title"] for paper in loaded}, {"One", "Two"})
            self.assertTrue(all(paper["abstract"] for paper in loaded))
            store.close()

    def test_analysis_results_are_batched_and_review_state_is_persisted(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = AnalysisStore(Path(temp_dir) / "papers.sqlite")
            ids = []
            for n in range(35):
                paper = {"doi": f"10.99/{n}", "title": f"Paper {n}", "abstract": "Abstract text."}
                cache_key = f"cache-{n}"
                ids.append(store.upsert_paper(paper))
                store.start(cache_key, f"doi:10.99/{n}", f"hash-{n}", "qwen3:8b", "abstract", paper)
                store.complete(cache_key, {"research_purpose": "확인 불가"})

            statements = []
            store.connection.set_trace_callback(statements.append)
            baseline = {paper_id: store.analysis_results(paper_id) for paper_id in ids}
            old_select_count = sum(statement.lstrip().upper().startswith("SELECT") for statement in statements)
            self.assertEqual(sum(map(len, baseline.values())), len(ids))
            statements.clear()
            batched = store.analysis_results_many(ids)
            new_select_count = sum(statement.lstrip().upper().startswith("SELECT") for statement in statements)
            store.connection.set_trace_callback(None)
            self.assertEqual(old_select_count, 2 * len(ids))
            self.assertEqual(new_select_count, 2)  # 테이블 존재 여부 + 결과 일괄 조회
            self.assertEqual(sum(map(len, batched.values())), len(ids))
            store.set_review_status("cache-0", "reviewed")
            store.set_review_status("cache-1", "revision_required")
            self.assertEqual(store.analysis_results(ids[0])[0]["review_status"], "reviewed")
            self.assertEqual(store.analysis_results(ids[1])[0]["review_status"], "revision_required")
            self.assertEqual(store.analysis_results(ids[2])[0]["review_status"], "unreviewed")
            store.close()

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

    def test_paper_list_filters_text_and_uses_safe_sort_options(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db = ResearchDatabase(Path(temp_dir) / "papers.sqlite")
            db.upsert_paper({"doi": "10.88/a", "title": "Zeta survival", "abstract": "Cox model", "publication_date": "2024-01-01"})
            db.upsert_paper({"doi": "10.88/b", "title": "Alpha inference", "abstract": "Bayesian model", "publication_date": "2025-01-01"})

            self.assertEqual(db.count_papers(title_query="Bayesian"), 1)
            self.assertEqual(db.list_papers(title_query="Bayesian")[0]["title"], "Alpha inference")
            self.assertEqual([row["title"] for row in db.list_papers(sort_by="title", descending=False)],
                             ["Alpha inference", "Zeta survival"])
            self.assertEqual([row["title"] for row in db.list_papers(sort_by="publication_date")],
                             ["Alpha inference", "Zeta survival"])
            with self.assertRaises(DatabaseError):
                db.list_papers(sort_by="title; DROP TABLE papers")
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
                [{"openalex_id": "https://openalex.org/W2", "doi": "https://doi.org/10.1234/A", "title": "Paper A updated", "matched_keywords": ["inference"]}],
            )

            self.assertEqual(db.connection.execute("SELECT COUNT(*) FROM papers").fetchone()[0], 1)
            self.assertEqual(db.connection.execute("SELECT COUNT(*) FROM search_runs").fetchone()[0], 2)
            self.assertEqual(db.connection.execute("SELECT COUNT(*) FROM search_results").fetchone()[0], 2)
            self.assertEqual(db.search_history()[0]["status"], "completed")
            self.assertEqual(db.search_results(second_run)[0]["matched_keywords"], ["inference"])
            self.assertEqual(db.search_export_rows(first_run)[0]["title"], "Paper A")
            self.assertEqual(db.search_export_rows(second_run)[0]["title"], "Paper A updated")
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
