"""Ollama 초록 분석의 스키마·재시작·오류 복구 동작을 검사합니다."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from stat_research_ai.analysis.summarizer import (
    ANALYSIS_FIELDS,
    AnalysisStore,
    CallMetrics,
    SUPPORTED_MODELS,
    SummarizerConfig,
    SummarizerError,
    analyze_document,
    benchmark_models,
    export_jsonl,
    load_config,
    parse_model_json,
    process_papers,
    unload_model,
)
from stat_research_ai.analysis.documents import chunk_document, estimate_tokens, get_source_sections


def valid_analysis():
    return {
        "research_purpose": "회귀 모형의 예측 성능을 평가한다.",
        "statistical_model": "Cox 비례위험 모형 (Cox proportional hazards model)",
        "model_assumptions": ["비례위험 가정"],
        "estimation_method": "부분우도 추정 (partial likelihood)",
        "main_equations": ["확인 불가"],
        "evaluation_metrics": ["C-index"],
        "main_results": "모형별 성능 차이를 비교했다.",
        "limitations": "확인 불가",
        "future_research": "확인 불가",
        "unknown_information": ["표본 크기"],
        "evidence": [],
    }


class FakeOllamaClient:
    def __init__(self, outcomes=None, installed_models=None, loaded_models=None):
        self.outcomes = list(outcomes or [valid_analysis()])
        self.calls = []
        self.installed_models = list(installed_models or SUPPORTED_MODELS)
        self.loaded_models = list(loaded_models or [])

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0) if self.outcomes else valid_analysis()
        if isinstance(outcome, Exception):
            raise outcome
        self.loaded_models = [kwargs["model"]]
        return SimpleNamespace(message=SimpleNamespace(content=json.dumps(outcome, ensure_ascii=False)))

    def list(self):
        return SimpleNamespace(models=[SimpleNamespace(model=m, size=0) for m in self.installed_models])

    def ps(self):
        return SimpleNamespace(models=[SimpleNamespace(model=m, size=1_000, size_vram=500) for m in self.loaded_models])

    def generate(self, model, prompt, keep_alive):
        self.loaded_models = [m for m in self.loaded_models if m != model]
        return SimpleNamespace(response="")


def config_for(temp_dir, **overrides):
    defaults = {
        "input_csv": Path(temp_dir) / "input.csv",
        "database_path": Path(temp_dir) / "papers.sqlite",
        "output_jsonl": Path(temp_dir) / "results.jsonl",
        "benchmark_output_jsonl": Path(temp_dir) / "benchmark.jsonl",
        "model": "qwen3:8b",
        "relevance_model": "qwen3:8b",
        "deep_analysis_model": "qwen3.5:9b",
        "available_models": SUPPORTED_MODELS,
        "benchmark_models": SUPPORTED_MODELS,
        "base_url": "http://127.0.0.1:11434",
        "timeout_seconds": 30.0,
        "max_retries": 1,
        "retry_delay_seconds": 0.0,
        "temperature": 0.1,
        "context_length": 8192,
        "max_output_tokens": 1000,
        "chunk_size_tokens": 3500,
        "chunk_overlap_tokens": 160,
        "memory_reserve_gb": 0.0,
    }
    defaults.update(overrides)
    return SummarizerConfig(**defaults)


class SummarizerTests(unittest.TestCase):
    def test_config_reads_model_and_rejects_non_local_ollama(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.yaml"
            path.write_text(
                yaml.safe_dump(
                    {
                        "summarizer": {
                            "model": "qwen3:8b",
                            "base_url": "http://localhost:11434",
                            "input_csv": "papers.csv",
                            "database_path": "papers.sqlite",
                            "output_jsonl": "results.jsonl",
                        }
                    }
                ),
                encoding="utf-8",
            )
            config = load_config(path)
            self.assertEqual(config.model, "qwen3:8b")
            self.assertEqual(config.base_url, "http://localhost:11434")

            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            raw["summarizer"]["base_url"] = "https://example.com"
            path.write_text(yaml.safe_dump(raw), encoding="utf-8")
            with self.assertRaisesRegex(SummarizerError, "localhost"):
                load_config(path)

    def test_json_parser_requires_all_fields_and_marks_empty_text_unknown(self):
        result = valid_analysis()
        result["limitations"] = "  "
        result["model_assumptions"] = []
        parsed = parse_model_json(json.dumps(result, ensure_ascii=False))
        self.assertEqual(parsed["limitations"], "확인 불가")
        self.assertEqual(parsed["model_assumptions"], ["확인 불가"])
        self.assertEqual(set(parsed), set(ANALYSIS_FIELDS))

        with self.assertRaisesRegex(SummarizerError, "필수 필드"):
            parse_model_json('{"research_purpose":"only one field"}')

    def test_claim_without_matching_evidence_is_marked_unknown(self):
        paper = valid_analysis()
        paper["research_purpose"] = "근거 없는 구체적 주장입니다."
        from stat_research_ai.analysis.summarizer import _require_field_evidence

        grounded = _require_field_evidence(paper)

        self.assertEqual(grounded["research_purpose"], "확인 불가")
        self.assertEqual(grounded["statistical_model"], "확인 불가")

    def test_inline_citation_text_is_removed_from_claim_fields(self):
        paper = valid_analysis()
        paper["research_purpose"] = '연구 목적입니다. (evidence: "원문 인용")'
        paper["evidence"] = [{"field": "research_purpose", "quote": "원문 인용"}]
        from stat_research_ai.analysis.summarizer import _require_field_evidence

        grounded = _require_field_evidence(paper)

        self.assertEqual(grounded["research_purpose"], "연구 목적입니다.")

    def test_sequential_processing_skips_duplicates_and_missing_abstract(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = config_for(temp_dir)
            store = AnalysisStore(config.database_path)
            client = FakeOllamaClient()
            paper = {
                "openalex_id": "https://openalex.org/W1",
                "doi": "https://doi.org/10.1234/example",
                "title": "A survival analysis",
                "abstract": "We compare two survival models using the C-index.",
            }
            papers = [
                paper,
                {**paper, "doi": "10.1234/EXAMPLE"},
                {"openalex_id": "W2", "title": "No abstract paper", "abstract": ""},
            ]
            stats = process_papers(papers, config, store, ollama_client=client)
            self.assertEqual((stats.analyzed, stats.skipped, stats.unavailable_abstract, stats.failed), (1, 1, 1, 0))
            self.assertEqual(len(client.calls), 1)
            self.assertFalse(client.calls[0]["options"]["num_predict"] == 0)
            self.assertEqual(client.calls[0]["format"]["type"], "object")
            self.assertIn("PAPER_SECTION_UNTRUSTED_DATA", client.calls[0]["messages"][1]["content"])
            cached_row = store.connection.execute(
                "SELECT paper_id, analysis_role FROM paper_analyses WHERE status='completed'"
            ).fetchone()
            self.assertTrue(cached_row["paper_id"])
            self.assertEqual(cached_row["analysis_role"], "general_summary")
            self.assertEqual(len(store.analysis_results(cached_row["paper_id"])), 1)
            self.assertEqual(store.get_paper(cached_row["paper_id"])["doi_norm"], "10.1234/example")

            second = process_papers(papers, config, store, ollama_client=client)
            self.assertEqual((second.analyzed, second.skipped, second.unavailable_abstract), (0, 3, 0))
            self.assertEqual(len(client.calls), 1)

            exported = export_jsonl(store, config.output_jsonl)
            self.assertEqual(exported, 2)
            lines = [json.loads(line) for line in config.output_jsonl.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(lines), 2)
            self.assertEqual(lines[0]["analysis_metadata"]["analysis_scope"], "abstract")
            self.assertEqual(lines[1]["analysis_metadata"]["analysis_scope"], "metadata_only")
            self.assertEqual(lines[1]["analysis"]["main_results"], "확인 불가")
            store.close()

    def test_model_error_retries_then_succeeds(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = config_for(temp_dir, max_retries=1)
            store = AnalysisStore(config.database_path)
            client = FakeOllamaClient([RuntimeError("temporary Ollama issue"), valid_analysis()])
            paper = {"title": "Retry paper", "doi": "10.1/retry", "abstract": "An abstract."}
            with patch("stat_research_ai.analysis.summarizer.time.sleep"):
                stats = process_papers([paper], config, store, ollama_client=client)
            self.assertEqual((stats.analyzed, stats.failed), (1, 0))
            self.assertEqual(len(client.calls), 2)
            row = store.connection.execute("SELECT attempt_count, status FROM paper_analyses").fetchone()
            self.assertEqual((row["attempt_count"], row["status"]), (2, "completed"))
            store.close()

    def test_failed_paper_does_not_stop_next_and_can_recover_on_rerun(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = config_for(temp_dir, max_retries=0)
            store = AnalysisStore(config.database_path)
            papers = [
                {"title": "First paper", "doi": "10.1/first", "abstract": "Abstract one."},
                {"title": "Second paper", "doi": "10.1/second", "abstract": "Abstract two."},
            ]
            first_client = FakeOllamaClient([RuntimeError("offline"), valid_analysis()])
            first_stats = process_papers(papers, config, store, ollama_client=first_client)
            self.assertEqual((first_stats.analyzed, first_stats.failed), (1, 1))
            self.assertEqual(len(first_client.calls), 2)

            recovery_client = FakeOllamaClient()
            retry_stats = process_papers(papers, config, store, ollama_client=recovery_client)
            self.assertEqual((retry_stats.analyzed, retry_stats.skipped, retry_stats.failed), (1, 1, 0))
            self.assertEqual(len(recovery_client.calls), 1)
            failed_row = store.connection.execute(
                "SELECT attempt_count, status FROM paper_analyses WHERE paper_key = 'doi:10.1/first'"
            ).fetchone()
            self.assertEqual((failed_row["attempt_count"], failed_row["status"]), (2, "completed"))
            store.close()

    def test_map_reduce_keeps_verified_page_evidence(self):
        config = config_for(
            ".",
            chunk_size_tokens=6,
            chunk_overlap_tokens=0,
        )
        first = valid_analysis()
        first["evidence"] = [{"field": "main_results", "quote": "alpha result"}]
        second = valid_analysis()
        second["evidence"] = [{"field": "main_results", "quote": "beta result"}]
        reduced = valid_analysis()
        reduced["evidence"] = [{"field": "main_results", "quote": "alpha result"}]
        client = FakeOllamaClient([first, second, reduced])
        paper = {
            "title": "Map reduce paper",
            "sections": [
                {"section": "Results", "page": 4, "text": "alpha result"},
                {"section": "Discussion", "page": 5, "text": "beta result"},
            ],
        }

        analysis, strategy, chunk_count = analyze_document(paper, config, client, "qwen3:8b")

        self.assertEqual(strategy, "map_reduce")
        self.assertEqual(chunk_count, 2)
        self.assertEqual(len(client.calls), 3)
        self.assertIn("MAP_RESULTS_UNTRUSTED_DATA", client.calls[2]["messages"][1]["content"])
        self.assertEqual(analysis["evidence"][0]["quote"], "alpha result")
        self.assertEqual(analysis["evidence"][0]["page_start"], 4)

    def test_benchmark_runs_models_sequentially_and_records_each(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = config_for(
                temp_dir,
                benchmark_models=("qwen3:8b", "qwen3:14b"),
            )
            client = FakeOllamaClient(
                [valid_analysis(), valid_analysis()],
                installed_models=["qwen3:8b", "qwen3:14b"],
            )
            paper = {"title": "Benchmark paper", "abstract": "A short abstract."}

            results = benchmark_models(paper, config, ollama_client=client)

            self.assertEqual([item["status"] for item in results], ["completed", "completed"])
            self.assertEqual([item["model"] for item in results], ["qwen3:8b", "qwen3:14b"])
            self.assertTrue(all(item["summary"]["research_purpose"] for item in results))
            self.assertTrue(all("total_time_seconds" in item["metrics"] for item in results))
            self.assertEqual(client.loaded_models, [])
            self.assertEqual([call["model"] for call in client.calls], ["qwen3:8b", "qwen3:14b"])


if __name__ == "__main__":
    unittest.main()
