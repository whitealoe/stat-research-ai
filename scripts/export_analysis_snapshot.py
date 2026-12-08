"""실행 중인 격리 분석 DB에서 완료 요약과 원문 근거를 읽기 전용으로 내보냅니다."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path


def normalized(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip().casefold()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("database", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    uri = args.database.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT cache_key,model,prompt_version,analysis_scope,analysis_strategy,chunk_count,"
            "paper_json,analysis_json,status FROM paper_analyses WHERE status='completed' ORDER BY model,paper_id"
        ).fetchall()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as handle:
        for row in rows:
            paper = json.loads(row["paper_json"])
            analysis = json.loads(row["analysis_json"] or "{}")
            source_parts = [paper.get("abstract", ""), paper.get("full_text", "")]
            for section in paper.get("sections", []) or []:
                source_parts.append(section.get("text", ""))
            source = normalized("\n".join(source_parts))
            evidence = analysis.get("evidence", [])
            exact_matches = sum(1 for item in evidence if normalized(item.get("quote", "")) in source)
            result = {
                "cache_key": row["cache_key"], "title": paper.get("title"),
                "model": row["model"], "prompt_version": row["prompt_version"],
                "analysis_mode": paper.get("_analysis_mode", "legacy"),
                "analysis_scope": row["analysis_scope"], "analysis_strategy": row["analysis_strategy"],
                "chunk_count": row["chunk_count"], "status": row["status"],
                "json_schema_fields": len(analysis), "evidence_count": len(evidence),
                "exact_evidence_matches": exact_matches,
                "evidence_string_match_rate": exact_matches / len(evidence) if evidence else None,
                "json_valid": len(analysis) == 16,
                "known_claim_fields": sum(1 for key, value in analysis.items()
                                           if key not in {"evidence", "unknown_information"}
                                           and value not in ([], "", "확인 불가", ["확인 불가"])),
                "omitted_sections": paper.get("_omitted_sections", []),
                "summary": analysis, "evidence": evidence,
            }
            handle.write(json.dumps(result, ensure_ascii=False, sort_keys=True) + "\n")
    print(f"EXPORTED_ANALYSES={len(rows)} OUTPUT={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
