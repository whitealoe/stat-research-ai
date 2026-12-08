"""골드셋 및 논문 분석 품질 평가의 회귀 테스트."""

import json
import tempfile
import unittest
from pathlib import Path

from stat_research_ai.analysis.quality import (
    FIELDS, QualityEvaluationStore, aggregate_by_model, evaluate_analysis,
    export_evaluation, load_benchmark_jsonl, run_evaluation,
)
from stat_research_ai.analysis.summarizer import ANALYSIS_FIELDS, AnalysisStore


class QualityEvaluationTests(unittest.TestCase):
    def test_metrics_exclude_unknown_gold_and_support_aliases(self):
        gold = {"statistical_model": ["Cox proportional hazards model"],
                "model_assumptions": ["확인 불가"]}
        pred = {"statistical_model": ["Cox PH model", "Weibull model"],
                "model_assumptions": ["rare disease condition"], **{field: "확인 불가" for field in FIELDS if field not in {"statistical_model", "model_assumptions"}}}
        result = evaluate_analysis(gold, pred, {"Cox PH model": "Cox proportional hazards model"})
        self.assertEqual(result["aggregate"]["tp"], 1)
        self.assertEqual(result["aggregate"]["fp"], 1)
        self.assertEqual(result["aggregate"]["fn"], 0)
        self.assertEqual(result["fields"]["model_assumptions"]["status"], "excluded_unverified_or_empty_gold")
        self.assertEqual(result["aggregate"]["hallucination_rate_lexical_proxy"], 0.5)

    def test_legacy_error_regressions(self):
        # 기존 벤치마크에서 관찰된 분류·번역 오류를 동일 평가 규칙의 회귀 사례로 고정합니다.
        cases = [
            ("model_assumptions", ["proportional hazards"], ["proportional hazards", "rare disease condition"]),
            ("evaluation_metrics", ["C-index"], ["C-index", "odds ratio", "hazard ratio", "rate ratio"]),
            ("model_assumptions", ["proportional hazards"], ["proportional hazards", "case-control study design"]),
            ("statistical_model", ["undergraduate-level"], ["graduate-level"]),
        ]
        for field, expected_values, predicted_values in cases:
            with self.subTest(field=field, predicted=predicted_values):
                result = evaluate_analysis({field: expected_values}, {field: predicted_values})
                self.assertGreater(result["aggregate"]["fp"], 0)

    def test_gold_requires_verified_evaluation_split_and_paired_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = AnalysisStore(Path(tmp) / "quality.db")
            paper = {"title": "Toy survival paper", "doi": "10.1000/toy", "abstract": "abstract"}
            paper_id = store.upsert_paper(paper)
            quality = QualityEvaluationStore(store.connection)
            gold = {"statistical_model": ["Cox model"], "evaluation_metrics": ["C-index"]}
            quality.save_gold(paper_id, gold, "abstract", "development", "reviewer", "p. 2", True,
                              topic_area="생존분석", field_references={"statistical_model": "p. 3 · Cox model"})
            development_gold = next(row for row in quality.gold_sets("development") if row["paper_id"] == paper_id)
            self.assertEqual(development_gold["topic_area"], "생존분석")
            self.assertEqual(development_gold["field_references"]["statistical_model"], "p. 3 · Cox model")
            self.assertEqual(quality.gold_revisions(development_gold["gold_id"])[-1]["field_references"]["statistical_model"], "p. 3 · Cox model")
            quality.save_gold(paper_id, {"statistical_model": ["Cox model v2"]}, "abstract", "development", "reviewer", "p. 2", True,
                              topic_area="생존분석")
            development_gold = next(row for row in quality.gold_sets("development") if row["paper_id"] == paper_id)
            self.assertEqual([row["version"] for row in quality.gold_revisions(development_gold["gold_id"])], [1, 2])
            quality.save_gold(paper_id, gold, "abstract", "evaluation", "reviewer", "p. 2", False)
            with self.assertRaisesRegex(ValueError, "사람 확인을 마친 골드셋"):
                run_evaluation(quality, [{"paper_id": paper_id, "model": "a", "summary": gold}], "evaluation")
            quality.save_gold(paper_id, gold, "abstract", "evaluation", "reviewer", "p. 2", True)
            analyses = [
                {"paper_id": paper_id, "model": "model-a", "status": "completed", "analysis_scope": "abstract",
                 "summary": {"statistical_model": ["Cox model"], "evaluation_metrics": ["C-index"]},
                 "metrics": {"total_time_seconds": 2, "generated_tokens_per_second": 10, "model_memory_bytes": 100}},
                {"paper_id": paper_id, "model": "model-b", "status": "completed", "analysis_scope": "abstract",
                 "summary": {"statistical_model": ["Weibull model"], "evaluation_metrics": ["AUC"]}},
            ]
            run_id, result = run_evaluation(quality, analyses)
            self.assertEqual(len(result), 2)
            self.assertEqual(len(aggregate_by_model(quality.items(run_id))), 2)
            item = quality.items(run_id)[0]
            quality.set_human_judgment(item["item_id"], "statistical_model", "unsupported", "reviewer", "wrong model", "method_misclassification")
            self.assertEqual(quality.items(run_id)[0]["human_judgments"][0]["error_type"], "method_misclassification")
            csv_path, md_path = export_evaluation(quality.items(run_id), tmp, run_id)
            self.assertTrue(csv_path.exists())
            self.assertIn("proxy", md_path.read_text(encoding="utf-8"))
            store.close()

    def test_empty_verified_gold_does_not_allow_official_scores(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = AnalysisStore(Path(tmp) / "empty-gold.db")
            paper_id = store.upsert_paper({"title": "Empty gold"})
            quality = QualityEvaluationStore(store.connection)
            quality.save_gold(paper_id, {"statistical_model": ["확인 불가"]}, "abstract", "evaluation", verified=True)
            with self.assertRaisesRegex(ValueError, "사람 확인을 마친 골드셋"):
                run_evaluation(quality, [{"paper_id": paper_id, "model": "test", "summary": {}}])
            self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM quality_evaluation_runs").fetchone()[0], 0)
            store.close()

    def test_old_gold_schema_is_extended_without_losing_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            store = AnalysisStore(path)
            paper_id = store.upsert_paper({"title": "Legacy row"})
            store.connection.executescript("""
                CREATE TABLE analysis_gold_sets (
                    gold_id TEXT PRIMARY KEY, paper_id TEXT NOT NULL, scope TEXT NOT NULL,
                    split TEXT NOT NULL, gold_json TEXT NOT NULL, annotator TEXT NOT NULL DEFAULT '',
                    source_reference TEXT NOT NULL DEFAULT '', verified INTEGER NOT NULL DEFAULT 0,
                    version INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL,
                    UNIQUE(paper_id,scope,split));
                CREATE TABLE analysis_gold_revisions (
                    gold_id TEXT NOT NULL, version INTEGER NOT NULL, gold_json TEXT NOT NULL,
                    annotator TEXT NOT NULL DEFAULT '', source_reference TEXT NOT NULL DEFAULT '',
                    verified INTEGER NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(gold_id,version));
            """)
            store.connection.execute("INSERT INTO analysis_gold_sets VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("gold1", paper_id, "abstract", "evaluation", '{"statistical_model":"Cox"}', "reviewer", "p. 2", 1, 1, "2026-01-01"))
            store.connection.execute("INSERT INTO analysis_gold_revisions VALUES (?,?,?,?,?,?,?)",
                ("gold1", 1, '{"statistical_model":"Cox"}', "reviewer", "p. 2", 1, "2026-01-01"))
            store.connection.commit()
            quality = QualityEvaluationStore(store.connection)
            migrated = quality.gold_sets("evaluation")[0]
            revision = quality.gold_revisions("gold1")[0]
            self.assertEqual(migrated["gold"]["statistical_model"], "Cox")
            self.assertEqual(migrated["topic_area"], "")
            self.assertEqual(migrated["field_references"], {})
            self.assertEqual(revision["gold"]["statistical_model"], "Cox")
            store.close()

    def test_invalid_benchmark_json_is_counted_only_when_model_was_attempted(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = AnalysisStore(Path(tmp) / "quality.db")
            paper_id = store.upsert_paper({"title": "Toy", "abstract": "x"})
            quality = QualityEvaluationStore(store.connection)
            quality.save_gold(paper_id, {"statistical_model": ["Cox"]}, "abstract", "evaluation", verified=True)
            _, rows = run_evaluation(quality, [
                {"paper_id": paper_id, "model": "bad-json", "status": "failed", "analysis_scope": "abstract", "summary": None},
                {"paper_id": paper_id, "model": "missing", "status": "not_installed", "analysis_scope": "abstract", "summary": None},
            ])
            self.assertEqual(len(rows), 1)
            self.assertFalse(rows[0]["metrics"]["json_valid"])
            self.assertEqual(rows[0]["metadata"]["analysis_status"], "failed")
            store.close()

    def test_citation_string_match_is_separate_from_semantic_judgment(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = AnalysisStore(Path(tmp) / "citation.db")
            paper_id = store.upsert_paper({"title": "Evidence", "abstract": "Cox models use partial likelihood."})
            quality = QualityEvaluationStore(store.connection)
            quality.save_gold(paper_id, {"statistical_model": ["Cox model"]}, "abstract", "evaluation", verified=True)
            analysis = {field: "확인 불가" for field in ANALYSIS_FIELDS}
            analysis["statistical_model"] = "Weibull model"
            analysis["evidence"] = [{"field": "statistical_model", "quote": "Cox models use partial likelihood."}]
            _, rows = run_evaluation(quality, [{"paper_id": paper_id, "model": "test", "status": "completed",
                "analysis_scope": "abstract", "summary": analysis, "paper": {"abstract": "Cox models use partial likelihood."}}])
            self.assertEqual(rows[0]["metrics"]["citation_string_match"]["match_rate"], 1.0)
            self.assertEqual(rows[0]["metrics"]["aggregate"]["fp"], 1)
            store.close()

    def test_model_average_uses_only_common_papers(self):
        base = {"analysis_scope":"abstract", "metrics":{"aggregate":{"precision":1.0,"recall":1.0,"f1":1.0,
            "hallucination_rate_lexical_proxy":0.0},"numeric_aggregate":{"precision":1,"recall":1,"f1":1},"json_valid":True}, "metadata":{}}
        items = [{**base,"model":"a","paper_id":"p1"},{**base,"model":"a","paper_id":"p2"},
                 {**base,"model":"b","paper_id":"p1"}]
        result={row["model"]:row for row in aggregate_by_model(items)}
        self.assertEqual(result["a"]["paper_count"],2)
        self.assertEqual(result["a"]["paired_paper_count"],1)
        self.assertEqual(result["b"]["paired_paper_count"],1)

    def test_benchmark_jsonl_matches_database_paper_by_doi(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = AnalysisStore(Path(tmp) / "link.db")
            paper_id = store.upsert_paper({"title": "Matching", "doi": "10.1000/abc", "abstract": "Source."})
            path = Path(tmp) / "benchmark.jsonl"
            path.write_text(json.dumps({"model":"qwen3:8b","status":"completed","analysis_scope":"abstract",
                "paper":{"title":"Different title","doi":"https://doi.org/10.1000/ABC"},"summary":{}},ensure_ascii=False)+"\n",encoding="utf-8")
            records = load_benchmark_jsonl(path, store)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["paper_id"], paper_id)
            self.assertEqual(records[0]["paper"]["abstract"], "Source.")
            store.close()


if __name__ == "__main__":
    unittest.main()
