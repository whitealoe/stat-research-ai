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
    AnalysisCancelled,
    AnalysisStore,
    CallMetrics,
    SUPPORTED_MODELS,
    SummarizerConfig,
    SummarizerError,
    _compact_reduce_input,
    _call_ollama,
    _group_summaries,
    _restore_map_claims_when_reduce_omits_them,
    analyze_document,
    analysis_cache_key,
    benchmark_models,
    export_jsonl,
    load_config,
    parse_model_json,
    process_papers,
    unload_model,
)
from stat_research_ai.analysis.documents import SourceSection, chunk_document, estimate_tokens, get_source_sections


def valid_analysis():
    return {
        "research_background": "확인 불가",
        "research_purpose": "회귀 모형의 예측 성능을 평가한다.",
        "statistical_model": "Cox 비례위험 모형 (Cox proportional hazards model)",
        "model_assumptions": ["비례위험 가정"],
        "estimation_method": "부분우도 추정 (partial likelihood)",
        "main_equations": ["확인 불가"],
        "evaluation_metrics": ["C-index"],
        "main_results": "모형별 성능 차이를 비교했다.",
        "theoretical_properties": ["확인 불가"],
        "simulation_design": ["확인 불가"],
        "real_data_analysis": "확인 불가",
        "conclusions": "확인 불가",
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
        "analysis_mode": "deep",
    }
    defaults.update(overrides)
    return SummarizerConfig(**defaults)


class SummarizerTests(unittest.TestCase):
    def test_reduce_grouping_limits_claims_per_call(self):
        summaries = [{"analysis": {"main_results": str(index)}} for index in range(11)]
        groups = _group_summaries(summaries, token_budget=100_000)
        self.assertEqual([len(group) for group in groups], [5, 5, 1])

    def test_reduce_restores_only_consistent_map_claims_with_source_evidence(self):
        first = valid_analysis()
        first["evidence"] = [{"field": "research_purpose", "quote": "purpose phrase",
                               "page_start": 1, "page_end": 1, "section": "abstract"}]
        final = valid_analysis()
        final["research_purpose"] = "확인 불가"
        final["evidence"] = []
        restored = _restore_map_claims_when_reduce_omits_them(
            final, [{"analysis": first}]
        )
        self.assertEqual(restored["research_purpose"], first["research_purpose"])
        self.assertEqual(restored["evidence"][0]["quote"], "purpose phrase")

        second = valid_analysis()
        second["research_purpose"] = "서로 다른 주장"
        second["evidence"] = [{"field": "research_purpose", "quote": "other purpose",
                                "page_start": 2, "page_end": 2, "section": "results"}]
        conflict = _restore_map_claims_when_reduce_omits_them(
            final, [{"analysis": first}, {"analysis": second}]
        )
        self.assertEqual(conflict["research_purpose"], "확인 불가")

    def test_ollama_speed_is_hidden_when_reported_generation_exceeds_wall_time(self):
        valid = CallMetrics(output_tokens=100, eval_duration_ns=10_000_000_000)
        invalid = CallMetrics(
            output_tokens=100, eval_duration_ns=10_000_000_000,
            duration_anomaly_count=1,
        )

        self.assertEqual(valid.generated_tokens_per_second, 10.0)
        self.assertIsNone(invalid.generated_tokens_per_second)

    def test_ollama_call_marks_duration_longer_than_wall_clock_as_invalid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            response = SimpleNamespace(
                message=SimpleNamespace(content=json.dumps(valid_analysis(), ensure_ascii=False)),
                prompt_eval_count=10, eval_count=20, prompt_eval_duration=100_000_000,
                eval_duration=2_000_000_000, load_duration=0,
            )

            class DurationClient(FakeOllamaClient):
                def chat(self, **_kwargs):
                    return response

            metrics = CallMetrics()
            with patch("stat_research_ai.analysis.summarizer.time.perf_counter",
                       side_effect=[0.0, 1.0, 2.0, 2.001]):
                _call_ollama("source text", "Results", 1, 1, config_for(temp_dir),
                             DurationClient(), "qwen3:8b", metrics)
            self.assertEqual(metrics.duration_anomaly_count, 1)
            self.assertIsNone(metrics.generated_tokens_per_second)
            self.assertFalse(metrics.call_records[0]["duration_metrics_valid"])

    def test_reduce_input_compaction_keeps_evidence_supported_claims(self):
        compact = _compact_reduce_input({
            "section": "Methods", "page_start": 2, "page_end": 2,
            "analysis": {**valid_analysis(), "evidence": [{"field": "statistical_model", "quote": "Cox model", "page_start": 2}]},
        })
        self.assertEqual(compact["analysis"]["statistical_model"], "Cox 비례위험 모형 (Cox proportional hazards model)")
        self.assertEqual(compact["analysis"]["evidence"][0]["quote"], "Cox model")
        self.assertNotIn("research_background", compact["analysis"])
        self.assertNotIn("unknown_information", compact["analysis"])

    def test_analysis_cancel_callback_stops_before_next_model_call(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = config_for(temp_dir)
            client = FakeOllamaClient()
            with self.assertRaises(AnalysisCancelled):
                analyze_document(
                    {"title": "Cancel paper", "abstract": "A short abstract."},
                    config, client, "qwen3:8b", progress_callback=lambda _event: True,
                )
            self.assertEqual(client.calls, [])

    def test_partial_chunk_results_are_reused_after_a_failed_map_chunk(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = config_for(temp_dir, max_retries=0, chunk_size_tokens=400, chunk_overlap_tokens=0)
            paper = {"title": "Chunk retry paper", "abstract": " ".join(f"word{i}" for i in range(1200))}
            with AnalysisStore(config.database_path) as store:
                first_client = FakeOllamaClient(outcomes=[valid_analysis(), RuntimeError("simulated chunk failure")])
                failed = process_papers([paper], config, store, first_client)
                self.assertEqual(failed.failed, 1)
                cached_rows = store.connection.execute("SELECT COUNT(*) FROM analysis_chunk_cache").fetchone()[0]
                self.assertEqual(cached_rows, 1)

                retry_client = FakeOllamaClient()
                recovered = process_papers([paper], config, store, retry_client)
                self.assertEqual(recovered.analyzed, 1)
                self.assertEqual(recovered.profiles[0]["chunk_cache_hits"], 1)
                self.assertGreater(recovered.profiles[0]["chunk_cache_hit_rate"], 0)
                self.assertEqual(recovered.profiles[0]["map_call_count"], recovered.profiles[0]["chunk_count"] - 1)
                self.assertEqual(len(retry_client.calls), recovered.profiles[0]["ollama_calls"])

    def test_analysis_modes_choose_expected_source_and_keep_cache_separate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = config_for(temp_dir)
            paper = {"title": "Mode paper", "abstract": "ABSTRACT-ONLY-TEXT",
                     "sections": [{"section": "Methods", "text": "FULL-TEXT-METHOD"}]}
            client = FakeOllamaClient()
            analysis, _, chunks = analyze_document(paper, config, client, "qwen3:8b", analysis_mode="quick")
            self.assertEqual(chunks, 1)
            prompt = client.calls[0]["messages"][1]["content"]
            self.assertIn("ABSTRACT-ONLY-TEXT", prompt)
            self.assertNotIn("FULL-TEXT-METHOD", prompt)
            quick_key = analysis_cache_key(paper, config, analysis_mode="quick")[0]
            deep_key = analysis_cache_key(paper, config, analysis_mode="deep")[0]
            self.assertNotEqual(quick_key, deep_key)
            digest_a = analysis_cache_key(paper, config, analysis_mode="quick", model_digest="a")[0]
            digest_b = analysis_cache_key(paper, config, analysis_mode="quick", model_digest="b")[0]
            self.assertNotEqual(digest_a, digest_b)
            parser_a = analysis_cache_key({**paper, "parser_version": "1"}, config, analysis_mode="quick")[0]
            parser_b = analysis_cache_key({**paper, "parser_version": "2"}, config, analysis_mode="quick")[0]
            self.assertNotEqual(parser_a, parser_b)

            parsed_pdf_paper = {"title": "Parsed PDF abstract", "abstract": "", "sections": [
                {"section": "Abstract", "text": "PDF-ABSTRACT-ONLY", "page_start": 1, "page_end": 1},
                {"section": "Results", "text": "PDF-RESULTS-MUST-NOT-BE-USED", "page_start": 4, "page_end": 4},
            ]}
            pdf_client = FakeOllamaClient()
            analyze_document(parsed_pdf_paper, config, pdf_client, "qwen3:8b", analysis_mode="quick")
            pdf_prompt = pdf_client.calls[0]["messages"][1]["content"]
            self.assertIn("PDF-ABSTRACT-ONLY", pdf_prompt)
            self.assertNotIn("PDF-RESULTS-MUST-NOT-BE-USED", pdf_prompt)

    def test_standard_mode_omits_unselected_sections_but_keeps_core_evidence_inputs(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = config_for(temp_dir, chunk_size_tokens=256, chunk_overlap_tokens=0)
            sections = [
                SourceSection("Abstract", "ABSTRACT CORE", 1, 1),
                SourceSection("Methods", "METHODS CORE", 2, 2),
                SourceSection("Results", "RESULTS CORE", 3, 3),
                SourceSection("Appendix", "APPENDIX EXCLUDED", 4, 4),
                SourceSection("References", "REFERENCES EXCLUDED", 5, 5),
            ]
            paper = {"title": "Standard paper"}
            client = FakeOllamaClient()
            analyze_document(paper, config, client, "qwen3:8b", sections=sections, analysis_mode="standard")
            prompts = "\n".join(call["messages"][1]["content"] for call in client.calls)
            for marker in ("ABSTRACT CORE", "METHODS CORE", "RESULTS CORE"):
                self.assertIn(marker, prompts)
            self.assertNotIn("APPENDIX EXCLUDED", prompts)
            self.assertNotIn("REFERENCES EXCLUDED", prompts)

    def test_actual_prompt_token_count_calibrates_following_chunks(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = config_for(temp_dir, chunk_size_tokens=400, chunk_overlap_tokens=0, max_output_tokens=1000)

            class TokenReportingClient(FakeOllamaClient):
                def chat(self, **kwargs):
                    result = super().chat(**kwargs)
                    return SimpleNamespace(
                        message=result.message, prompt_eval_count=10_000, eval_count=5,
                        eval_duration=1_000_000, load_duration=0,
                    )

            client = TokenReportingClient()
            metrics = CallMetrics()
            analysis, _strategy, chunks = analyze_document(
                {"title": "Calibration paper", "abstract": " ".join(["word"] * 1_200)},
                config, client, "qwen3:8b", metrics=metrics,
            )
            self.assertGreater(metrics.token_calibration_samples, 0)
            self.assertGreater(metrics.token_estimation_ratio, 1.0)
            self.assertGreater(len(client.calls), 3)
            self.assertEqual(len(analysis), len(ANALYSIS_FIELDS))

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

    def test_malformed_evidence_is_dropped_so_claims_can_be_marked_unknown(self):
        result = valid_analysis()
        result["research_purpose"] = "근거가 확인되지 않은 주장"
        result["evidence"] = [{"field": "not_a_schema_field", "quote": "fabricated"}, None]
        parsed = parse_model_json(json.dumps(result, ensure_ascii=False))
        from stat_research_ai.analysis.summarizer import _require_field_evidence
        grounded = _require_field_evidence(parsed)
        self.assertEqual(grounded["evidence"], [])
        self.assertEqual(grounded["research_purpose"], "확인 불가")

    def test_truncated_json_keeps_only_complete_fields_and_marks_rest_unknown(self):
        result = valid_analysis()
        raw = json.dumps(result, ensure_ascii=False)
        cut = raw.rfind(', "main_results"')
        partial = raw[:cut] + ', "main_results": "응답이 여기서 끊김'
        parsed = parse_model_json(partial)
        self.assertEqual(parsed["research_purpose"], result["research_purpose"])
        self.assertEqual(parsed["main_results"], "확인 불가")
        self.assertTrue(any("중간에 끊겨" in item for item in parsed["unknown_information"]))

    def test_claim_with_unsupported_number_or_equation_is_marked_unknown(self):
        from stat_research_ai.analysis.summarizer import _require_field_evidence
        result = valid_analysis()
        result["main_results"] = "위험비는 2.7이었다."
        result["evidence"] = [{"field": "main_results", "quote": "위험비를 비교했다."}]
        self.assertEqual(_require_field_evidence(result)["main_results"], "확인 불가")

        result = valid_analysis()
        result["main_equations"] = ["h(t)=0.5"]
        result["evidence"] = [{"field": "main_equations", "quote": "비례위험 모형을 적용했다."}]
        self.assertEqual(_require_field_evidence(result)["main_equations"], ["확인 불가"])

        result = valid_analysis()
        result["statistical_model"] = "Weibull survival model"
        result["evidence"] = [{"field": "statistical_model", "quote": "Deep survival analysis"}]
        self.assertEqual(_require_field_evidence(result)["statistical_model"], "확인 불가")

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
            self.assertTrue(all(item["prompt_version"] and item["generation_settings"] for item in results))
            self.assertTrue(all(item["input_sha256"] for item in results))
            self.assertEqual(client.loaded_models, [])
            self.assertEqual([call["model"] for call in client.calls], ["qwen3:8b", "qwen3:14b"])


if __name__ == "__main__":
    unittest.main()
