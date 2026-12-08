"""공개 PDF 원문 파이프라인과 설치 Ollama 모델을 격리 DB에서 프로파일합니다."""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path

import ollama
import psutil

from stat_research_ai.analysis.documents import SourceSection, chunk_document, select_standard_sections
from stat_research_ai.analysis.summarizer import (
    AnalysisStore, PROMPT_VERSION, SummarizerError, load_config, local_model_catalog,
    process_papers, unload_model,
)
from stat_research_ai.dashboard.service import serialized_ollama_call
from stat_research_ai.pdf.parser import PyMuPDFParser, page_sections


ROOT = Path(__file__).resolve().parents[1]
PAPERS = [
    ("fdfa19d72b58324bed740d3e0265e19f3502cffd125b07e591415aa7dcd9ab1c.pdf",
     "Deep Survival Analysis", "https://arxiv.org/abs/1608.02158", "1608.02158"),
    ("245df373e6bf691f162b9fb701943bcc282e0a394ee2573d57c17e2560d3d976.pdf",
     "OPSurv: Orthogonal Polynomials Quadrature Algorithm for Survival Analysis", "https://arxiv.org/abs/2402.01955", "2402.01955"),
    ("585be1be6b30bf68f2c9394851c308e458bc5b5190643b3237a5b56e7ac1aa32.pdf",
     "Deep Recurrent Survival Analysis", "https://arxiv.org/abs/1809.02403", "1809.02403"),
]


def _memory_sampler(stop: threading.Event, maximum: dict[str, int]) -> None:
    process = psutil.Process()
    while not stop.wait(0.25):
        try:
            maximum["process_rss"] = max(maximum["process_rss"], process.memory_info().rss)
            memory = psutil.virtual_memory()
            maximum["system_used"] = max(maximum["system_used"], memory.total - memory.available)
        except psutil.Error:
            return


def profile_paper(pdf_path: Path, title: str, url: str, arxiv_id: str, mode: str,
                  model: str, store: AnalysisStore, config, include_download: bool = False) -> dict:
    """PDF 파싱·섹션화·분석 각 구간의 실제 경과시간과 토큰을 기록합니다."""
    download_seconds = None
    pdf_size_bytes = pdf_path.stat().st_size
    temporary_download = None
    if include_download:
        # 기존 콘텐츠 해시 파일을 복사하거나 재사용하지 않고 공개 arXiv PDF를 임시 경로로 받습니다.
        from stat_research_ai.pdf.fetcher import PDFDownloader
        temporary_download = Path(tempfile.mkdtemp(prefix="statresearch-pdf-download-"))
        started = time.perf_counter()
        asset = PDFDownloader(temporary_download, 50, 60, 5).download(f"https://arxiv.org/pdf/{arxiv_id}", "arxiv")
        download_seconds = time.perf_counter() - started
        pdf_path = asset.path
        pdf_size_bytes = asset.size_bytes

    parse_start = time.perf_counter()
    parsed = PyMuPDFParser().parse(pdf_path)
    parse_seconds = time.perf_counter() - parse_start
    section_start = time.perf_counter()
    page_blocks = page_sections(parsed)
    sections = [SourceSection(row["name"], row["text"], row.get("page_start"), row.get("page_end"))
                for row in page_blocks]
    section_seconds = time.perf_counter() - section_start
    if temporary_download:
        shutil.rmtree(temporary_download, ignore_errors=True)
    chunks = chunk_document(sections, config.chunk_size_tokens, config.chunk_overlap_tokens)
    selected_sections = sections
    omitted = []
    if mode == "standard":
        selected_sections, omitted = select_standard_sections(sections)
        chunks = chunk_document(selected_sections, config.chunk_size_tokens, config.chunk_overlap_tokens)

    paper = {
        "title": title, "arxiv_id": arxiv_id, "landing_page_url": url,
        "abstract": "", "sections": [{"section": s.name, "text": s.text,
                       "page_start": s.page_start, "page_end": s.page_end} for s in sections],
        "parser_version": parsed.get("parser_version"),
    }
    paper["doi"] = ""
    paper_id = store.upsert_paper(paper)
    before_memory = psutil.virtual_memory()
    maximum = {"process_rss": psutil.Process().memory_info().rss,
               "system_used": before_memory.total - before_memory.available}
    stop = threading.Event()
    sampler = threading.Thread(target=_memory_sampler, args=(stop, maximum), daemon=True)
    sampler.start()
    start = time.perf_counter()
    def report_progress(event: dict) -> bool:
        print("PROGRESS=" + json.dumps({"paper": title, "model": model, **event}, ensure_ascii=False), flush=True)
        return False
    stats = process_papers([paper], replace(config, model=model), store, role="general_summary",
                           analysis_mode=mode, progress_callback=report_progress)
    total_seconds = time.perf_counter() - start
    stop.set()
    sampler.join(timeout=2)
    profile = stats.profiles[0] if stats.profiles else {
        "paper_key": f"arxiv:{arxiv_id}", "model": model, "analysis_mode": mode,
        "cache_hit": stats.skipped == 1, "total_time_seconds": total_seconds,
        "ollama_calls": 0, "input_tokens": 0, "output_tokens": 0,
        "chunk_count": 0, "calls": [],
    }
    analysis_seconds = profile.get("total_time_seconds", total_seconds)
    profile.update({
        "title": title, "arxiv_id": arxiv_id, "pdf_bytes": pdf_size_bytes,
        "pdf_download_seconds": download_seconds, "pdf_download_cache_hit": download_seconds is None,
        "pdf_parse_seconds": round(parse_seconds, 4), "section_split_seconds": round(section_seconds, 4),
        "source_pages": parsed.get("page_count"), "section_count": len(sections),
        "candidate_chunk_count": len(chunk_document(sections, config.chunk_size_tokens, config.chunk_overlap_tokens)),
        "selected_chunk_count": len(chunks), "omitted_sections": omitted,
        "analysis_time_seconds": analysis_seconds,
        "total_time_seconds": round(analysis_seconds + parse_seconds + section_seconds + (download_seconds or 0), 4),
        "max_process_rss_bytes": max(maximum["process_rss"], profile.get("max_rss_bytes", 0)),
        "max_system_used_bytes": maximum["system_used"],
        "available_memory_before_bytes": before_memory.available,
        "available_memory_after_bytes": psutil.virtual_memory().available,
        "parser_version": parsed.get("parser_version"), "mode": mode,
        "prompt_version": PROMPT_VERSION,
    })
    completed = next((row for row in store.analysis_results(paper_id)
                      if row.get("model") == model and row.get("status") == "completed"), None)
    if completed:
        analysis = completed.get("analysis") or {}
        source_text = "\n".join([paper.get("abstract", ""), *(section.text for section in sections)])
        evidence = analysis.get("evidence", [])
        normalized_source = " ".join(source_text.split()).casefold()
        exact_matches = sum(1 for item in evidence
                           if " ".join(item.get("quote", "").split()).casefold() in normalized_source)
        profile.update({
            "json_valid": len(analysis) == 16,
            "evidence_count": len(evidence),
            "exact_evidence_matches": exact_matches,
            "evidence_string_match_rate": exact_matches / len(evidence) if evidence else None,
            "known_claim_field_count": sum(1 for key, value in analysis.items()
                if key not in {"evidence", "unknown_information"}
                and value not in ([], "", "확인 불가", ["확인 불가"])),
            "summary": analysis,
            "evidence": evidence,
            "analysis_cache_key": completed.get("cache_key"),
        })
    return profile


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    parser.add_argument("--output-dir", default=str(ROOT / "reports" / "phase_2_5_2"))
    parser.add_argument("--include-download", action="store_true")
    parser.add_argument("--baseline-deep", action="store_true")
    parser.add_argument("--models", default="qwen3.5:9b,qwen3:8b,qwen3:14b")
    parser.add_argument("--mode", choices=("standard", "deep", "quick"), default="standard")
    parser.add_argument("--paper-index", type=int, help="특정 공개 PDF 한 편만 선택합니다(1부터 시작).")
    parser.add_argument("--verify-cache", action="store_true", help="같은 분석을 재요청해 DB 분석 캐시를 검증합니다.")
    args = parser.parse_args()
    if args.paper_index is not None and not 1 <= args.paper_index <= len(PAPERS):
        parser.error(f"--paper-index는 1부터 {len(PAPERS)} 사이여야 합니다.")
    selected_papers = [PAPERS[args.paper_index - 1]] if args.paper_index else PAPERS
    config = load_config(args.config)
    client = ollama.Client(host=config.base_url, timeout=config.timeout_seconds)
    catalog = local_model_catalog(client)
    print("INSTALLED_MODELS=" + json.dumps({k: {"size": v.get("size"), "digest": v.get("digest")}
                                           for k, v in catalog.items()}, ensure_ascii=False), flush=True)
    selected_models = list(dict.fromkeys(part.strip() for part in args.models.split(",") if part.strip()))
    missing = [model for model in selected_models if model not in catalog]
    if missing:
        raise SummarizerError("비교 대상 모델이 설치되지 않았습니다: " + ", ".join(missing))
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="statresearch-profile-") as temporary:
        db_path = Path(temporary) / "profile.sqlite"
        with AnalysisStore(db_path) as store:
            if args.baseline_deep:
                filename, title, url, arxiv_id = PAPERS[0]
                with serialized_ollama_call():
                    records.append(profile_paper(ROOT / "data/pdf" / filename, title, url, arxiv_id,
                                                 "deep", "qwen3:8b", store, config, args.include_download))
                    try:
                        unload_model(client, "qwen3:8b")
                    except Exception as exc:
                        print(f"WARN_MODEL_UNLOAD=qwen3:8b: {exc}", flush=True)
            for model in selected_models:
                model_size = int(catalog[model].get("size") or 0)
                required = model_size + int(config.memory_reserve_gb * 1024**3)
                available = psutil.virtual_memory().available
                if required and available < required:
                    records.append({"model": model, "status": "insufficient_memory", "required_bytes": required,
                                    "available_bytes": available, "analysis_mode": "standard"})
                    continue
                for paper_index, (filename, title, url, arxiv_id) in enumerate(selected_papers):
                    with serialized_ollama_call():
                        record = profile_paper(ROOT / "data/pdf" / filename, title, url, arxiv_id,
                                               args.mode, model, store, config,
                                               args.include_download and not any(r.get("pdf_download_seconds") is not None for r in records))
                    record["status"] = "completed"
                    record["model_digest"] = catalog[model].get("digest")
                    record["available_memory_before_bytes"] = available
                    record["run_label"] = "cold_analysis"
                    records.append(record)
                    print(json.dumps({k: record.get(k) for k in (
                        "title", "model", "mode", "total_time_seconds", "chunk_count", "ollama_calls",
                        "input_tokens", "output_tokens", "model_load_seconds", "prompt_eval_seconds",
                        "token_generation_seconds", "max_process_rss_bytes")}, ensure_ascii=False), flush=True)
                    if args.verify_cache:
                        with serialized_ollama_call():
                            cached_record = profile_paper(ROOT / "data/pdf" / filename, title, url,
                                                          arxiv_id, args.mode, model, store, config)
                        cached_record["status"] = "completed"
                        cached_record["model_digest"] = catalog[model].get("digest")
                        cached_record["run_label"] = "analysis_cache_reuse"
                        records.append(cached_record)
                try:
                    with serialized_ollama_call():
                        unload_model(client, model)
                except Exception as exc:
                    print(f"WARN_MODEL_UNLOAD={model}: {exc}", flush=True)
    jsonl_path = output / "analysis_profiles.jsonl"
    jsonl_path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
    csv_path = output / "analysis_profiles.csv"
    columns = sorted({key for row in records for key, value in row.items() if not isinstance(value, (dict, list))})
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in records:
            writer.writerow({key: row.get(key) for key in columns})
    print(f"PROFILE_JSONL={jsonl_path}\nPROFILE_CSV={csv_path}\nPROFILE_RECORDS={len(records)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
