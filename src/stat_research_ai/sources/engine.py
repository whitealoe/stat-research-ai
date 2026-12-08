"""다중 출처 검색, 오류 격리, 가중 결과 통합."""

from __future__ import annotations

import time
import hashlib
import json
from collections import defaultdict
from typing import Any

from stat_research_ai.sources.arxiv import ArxivAdapter
from stat_research_ai.sources.common import SearchRequest, SourceAdapter
from stat_research_ai.sources.openalex import OpenAlexAdapter, SearchConfig, normalize_doi, normalize_title
from stat_research_ai.sources.pubmed import PubMedAdapter
from stat_research_ai.storage.database import ResearchDatabase


def weighted_interleave(pools: list[tuple[str, str, float, list[dict[str, Any]]]], limit: int) -> list[dict[str, Any]]:
    """출처·검색어 풀을 안정적인 가중 라운드로빈 방식으로 섞습니다.

    풀 키를 정렬해 config 순서가 결과 순서에 직접 영향을 주지 않게 합니다.
    """
    ordered = sorted(pools, key=lambda item: (item[0], item[1]))
    chosen: list[dict[str, Any]] = []
    positions = [0] * len(ordered)
    # smooth weighted round robin: positive configured weights receive proportional slots.
    current = [0.0] * len(ordered)
    weights = [max(0.001, float(item[2])) for item in ordered]
    total_weight = sum(weights)
    while len(chosen) < limit:
        eligible = [i for i, item in enumerate(ordered) if positions[i] < len(item[3])]
        if not eligible:
            break
        for i in eligible:
            current[i] += weights[i]
        i = max(eligible, key=lambda index: (current[index], ordered[index][0], ordered[index][1]))
        current[i] -= total_weight
        source, keyword, _, papers = ordered[i]
        paper = dict(papers[positions[i]])
        positions[i] += 1
        paper["source"] = str(paper.get("source") or source)
        paper["matched_keywords"] = list(dict.fromkeys([*paper.get("matched_keywords", []), keyword]))
        paper["sources"] = list(dict.fromkeys([*paper.get("sources", []), source]))
        chosen.append(paper)
    return chosen


def _identity(paper: dict[str, Any]) -> tuple[str, str]:
    doi = normalize_doi(paper.get("doi"))
    if doi:
        return "doi", doi
    source = str(paper.get("source", "")).casefold()
    external = paper.get("pmid") if source == "pubmed" else paper.get("arxiv_id") if source == "arxiv" else paper.get("openalex_id")
    if external:
        if source == "arxiv":
            from stat_research_ai.sources.arxiv import normalize_arxiv_id
            external = normalize_arxiv_id(str(external))
        return source, str(external).casefold()
    return "title", normalize_title(paper.get("title"))


def deduplicate_candidates(papers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """DOI/출처 ID로 중복을 합치고, arXiv와 출판판은 제목만으로 병합하지 않습니다."""
    merged: list[dict[str, Any]] = []
    positions: dict[tuple[str, str], int] = {}
    title_positions: dict[str, list[int]] = defaultdict(list)
    for raw in papers:
        paper = dict(raw)
        key = _identity(paper)
        title = normalize_title(paper.get("title"))
        position = positions.get(key)
        # 제목 병합은 DOI가 없는 비-preprint 두 출처 간에만 허용합니다.
        is_preprint = str(paper.get("source", "")).casefold() == "arxiv" or bool(paper.get("arxiv_id"))
        if position is None and not is_preprint and title:
            for candidate in title_positions.get(title, []):
                prior_doi = normalize_doi(merged[candidate].get("doi"))
                incoming_doi = normalize_doi(paper.get("doi"))
                if not prior_doi or not incoming_doi or prior_doi == incoming_doi:
                    position = candidate
                    break
        if position is None:
            position = len(merged)
            merged.append(paper)
            positions[key] = position
            if title and not is_preprint:
                title_positions[title].append(position)
            continue
        existing = merged[position]
        existing["matched_keywords"] = list(dict.fromkeys([*existing.get("matched_keywords", []), *paper.get("matched_keywords", [])]))
        existing["sources"] = list(dict.fromkeys([*existing.get("sources", []), existing.get("source", ""), *paper.get("sources", []), paper.get("source", "")]))
        metadata_by_source = existing.setdefault("source_metadata", {})
        metadata_by_source.setdefault(str(existing.get("source", "unknown")), dict(existing))
        metadata_by_source[str(paper.get("source", "unknown"))] = dict(paper)
        for field, value in paper.items():
            if existing.get(field) in (None, "", []) and value not in (None, "", []):
                existing[field] = value
        positions[key] = position
    return merged


def search_all(config: SearchConfig, database: ResearchDatabase, *,
               source_names: tuple[str, ...] = ("openalex", "pubmed", "arxiv"),
               source_weights: dict[str, float] | None = None,
               keyword_weights: dict[str, float] | None = None,
               keyword_limits: dict[str, int] | None = None,
               per_keyword_limit: int | None = None,
               cache_ttl_hours: float = 24,
               adapters: dict[str, SourceAdapter] | None = None) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """선택 출처를 검색하고 부분 실패를 기록한 뒤 결과를 통합 저장합니다."""
    weights = {name: 1.0 for name in source_names}
    weights.update(source_weights or {})
    kw_weights = {keyword: 1.0 for keyword in config.keywords}
    kw_weights.update(keyword_weights or {})
    kw_limits = {keyword: int(per_keyword_limit or config.max_results) for keyword in config.keywords}
    kw_limits.update({key: int(value) for key, value in (keyword_limits or {}).items() if key in kw_limits})
    active = adapters or {
        "openalex": OpenAlexAdapter(timeout_seconds=config.timeout_seconds, max_retries=config.max_retries),
        "pubmed": PubMedAdapter(timeout_seconds=config.timeout_seconds, max_retries=config.max_retries),
        "arxiv": ArxivAdapter(timeout_seconds=config.timeout_seconds, max_retries=config.max_retries),
    }
    query = {"keywords": list(config.keywords), "date_from": config.date_from.isoformat(),
             "date_to": config.date_to.isoformat(), "max_results": config.max_results,
             "sources": list(source_names), "source_weights": weights, "keyword_weights": kw_weights,
             "keyword_limits": {**{k: int(per_keyword_limit or config.max_results) for k in config.keywords}, **(keyword_limits or {})},
             "cache_ttl_hours": cache_ttl_hours}
    run_id = database.start_search("multi", query)
    pools: list[tuple[str, str, float, list[dict[str, Any]]]] = []
    source_runs: list[dict[str, Any]] = []
    for source in sorted(dict.fromkeys(source_names)):
        adapter = active.get(source)
        if adapter is None:
            continue
        for keyword in sorted(config.keywords):
            started = time.perf_counter()
            adapter_calls_before = getattr(adapter, "api_calls", 0)
            adapter_retries_before = getattr(adapter, "retries", 0)
            cache_key = hashlib.sha256(json.dumps({"source": source, "keyword": keyword,
                "from": config.date_from.isoformat(), "to": config.date_to.isoformat(),
                "limit": kw_limits[keyword]}, sort_keys=True).encode()).hexdigest()
            try:
                cached = database.get_source_cache(cache_key, cache_ttl_hours)
                if cached is not None:
                    result_papers, api_calls, retries = cached, 0, 0
                else:
                    result = adapter.search(SearchRequest(keyword, config.date_from, config.date_to,
                                                          min(max(1, kw_limits[keyword]), 10000)))
                    result_papers, api_calls, retries = result.papers, result.api_calls, result.retries
                    database.put_source_cache(cache_key, source, keyword, result_papers)
                weight = max(0.001, float(weights.get(source, 1))) * max(0.001, float(kw_weights.get(keyword, 1)))
                pools.append((source, keyword, weight, result_papers))
                info = {"source": source, "keyword": keyword, "status": "completed", "count": len(result_papers),
                        "api_calls": api_calls, "retries": retries, "cache_hit": cached is not None, "elapsed_seconds": time.perf_counter()-started}
                database.record_source_run(run_id, source, keyword, status="completed", result_count=len(result_papers),
                                           api_calls=api_calls, retries=retries, weight=weight,
                                           elapsed_seconds=info["elapsed_seconds"])
            except Exception as exc:  # 출처 한 곳의 실패로 다른 검색을 중단하지 않습니다.
                info = {"source": source, "keyword": keyword, "status": "failed", "count": 0,
                        "api_calls": max(0, getattr(adapter, "api_calls", 0)-adapter_calls_before),
                        "retries": max(0, getattr(adapter, "retries", 0)-adapter_retries_before),
                        "elapsed_seconds": time.perf_counter()-started, "error": str(exc)}
                database.record_source_run(run_id, source, keyword, status="failed", api_calls=info["api_calls"],
                                           retries=info["retries"], weight=float(weights.get(source, 1)),
                                           elapsed_seconds=info["elapsed_seconds"], error=str(exc))
            source_runs.append(info)
    candidates = deduplicate_candidates(weighted_interleave(pools, sum(len(item[3]) for item in pools)))
    papers = candidates[:config.max_results]
    if not any(x["status"] == "completed" and x["count"] for x in source_runs):
        database.finish_search(run_id, status="failed", error="모든 출처 검색이 실패했거나 결과가 없습니다.")
        return run_id, [], source_runs
    database.finish_search(run_id, papers)
    for paper in papers:
        if paper.get("source") == "arxiv" and paper.get("published_doi"):
            row = database.connection.execute("SELECT paper_id FROM paper_identifiers WHERE source='arxiv' AND external_id=?",
                                              (str(paper.get("arxiv_id", "")).casefold(),)).fetchone()
            if row:
                database.save_preprint_relation(row["paper_id"], str(paper["published_doi"]))
    return run_id, papers, source_runs
