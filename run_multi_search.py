"""설정에 지정된 학술 출처에서 검색해 SQLite와 CSV로 저장합니다."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

import yaml

from stat_research_ai.sources.engine import search_all
from stat_research_ai.sources.openalex import export_search_run, load_config
from stat_research_ai.storage.database import ResearchDatabase


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OpenAlex, PubMed, arXiv 다중 출처 검색")
    parser.add_argument("--config", default="config.yaml")
    args = parser.parse_args(argv)
    try:
        path = Path(args.config)
        search_config = load_config(path)
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        options = raw.get("search", {})
        with ResearchDatabase(search_config.database_path) as database:
            run_id, papers, providers = search_all(
                search_config, database,
                source_names=tuple(options.get("enabled_sources", ("openalex", "pubmed", "arxiv"))),
                source_weights=options.get("source_weights", {}),
                keyword_weights=options.get("keyword_weights", {}),
                keyword_limits=options.get("keyword_limits", {}),
                per_keyword_limit=int(options.get("per_keyword_limit", search_config.max_results)),
                cache_ttl_hours=float(options.get("cache_ttl_hours", 24)),
            )
            print(f"검색 실행: {run_id} · 통합 논문 {len(papers)}편")
            for item in providers:
                print(f"{item['source']} / {item['keyword']}: {item['status']} · {item['count']}편 · "
                      f"API {item['api_calls']}회 · 재시도 {item['retries']}회 · "
                      f"cache={'hit' if item.get('cache_hit') else 'miss'}"
                      + (f" · 오류: {item['error']}" if item.get("error") else ""))
            if not papers:
                return 1
            count = export_search_run(database, run_id, search_config.output_csv)
            print(f"CSV: {search_config.output_csv} ({count}편)")
            relevance = options.get("relevance", {})
            if relevance.get("auto_evaluate_after_search", False):
                from stat_research_ai.analysis.relevance import assess_papers
                from stat_research_ai.analysis.summarizer import load_config as load_summarizer_config, local_model_catalog
                import ollama
                summarizer_config = load_summarizer_config(path)
                client = ollama.Client(host=summarizer_config.base_url, timeout=summarizer_config.timeout_seconds)
                model = summarizer_config.relevance_model
                if model not in local_model_catalog(client):
                    raise RuntimeError(f"관련성 모델 '{model}'이 로컬 Ollama에 설치되어 있지 않습니다.")
                stats = assess_papers(papers, ", ".join(search_config.keywords), search_config.keywords,
                    database, model=model, base_url=summarizer_config.base_url,
                    timeout_seconds=summarizer_config.timeout_seconds,
                    weights=relevance.get("weights", {}),
                    max_ai_candidates=int(relevance.get("max_ai_candidates", 10)),
                    embedding_model=relevance.get("embedding_model") or None,
                    recency_half_life_days=float(relevance.get("recency_half_life_days", 1095)), client=client)
                failures = sum(item.get("status") == "failed" for item in stats["results"])
                print(f"AI 관련성 평가: 후보 {stats['evaluated_candidates']}편 · Ollama {stats['ai_calls']}회 · "
                      f"{stats['ai_seconds']:.1f}초 · 실패 {failures}편")
        return 0
    except Exception as exc:
        print(f"검색 실패: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
