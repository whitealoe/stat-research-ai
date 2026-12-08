"""통계학 논문 분석 결과의 골드셋 및 품질 평가 도구."""

from __future__ import annotations

import csv
import json
import re
import sqlite3
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from stat_research_ai.analysis.summarizer import ANALYSIS_FIELDS, LIST_FIELDS, STRING_FIELDS
from stat_research_ai.sources.openalex import normalize_doi, normalize_title

EVALUATOR_VERSION = "quality-evaluator-v1"
FIELDS = (
    "statistical_model", "model_assumptions", "estimation_method", "evaluation_metrics",
    "main_results", "main_equations", "theoretical_properties", "simulation_design",
    "real_data_analysis", "conclusions", "limitations", "future_research",
)
UNKNOWN_VALUES = {"", "확인 불가", "unknown", "n/a", "not reported", "확인되지 않음", "해당 없음", "not applicable"}
VERDICTS = {"supported", "partially_supported", "unsupported", "not_applicable"}
_NUMBER = re.compile(r"(?<![\w])[-+]?\d+(?:[.,]\d+)?(?:%|\s*(?:%|CI|\b))?", re.I)
_CITATION = re.compile(r"\[[^\]]{1,80}\]|\([^)]{0,100}\b(?:19|20)\d{2}\b[^)]*\)")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _norm(text: Any) -> str:
    value = str(text or "").casefold().replace("−", "-").replace("–", "-")
    value = _CITATION.sub(" ", value)
    value = re.sub(r"[^\w.%+-]+", " ", value, flags=re.UNICODE)
    return " ".join(value.split())


def _items(value: Any) -> list[str]:
    if value is None:
        return []
    values = value if isinstance(value, list) else [value]
    result = []
    for item in values:
        text = str(item or "").strip()
        if _norm(text) not in {_norm(item) for item in UNKNOWN_VALUES}:
            result.append(text)
    return result


def _aliases(value: Any, aliases: dict[str, str]) -> str:
    normalized = _norm(value)
    alias_map = {_norm(key): _norm(target) for key, target in aliases.items()}
    return alias_map.get(normalized, normalized)


def _overlap(expected: list[str], predicted: list[str], aliases: dict[str, str]) -> dict[str, Any]:
    """정규화 문자열/사용자 지정 동의어에 기반한 보수적 item 비교."""
    gold = [_aliases(item, aliases) for item in expected]
    pred = [_aliases(item, aliases) for item in predicted]
    unmatched = list(gold)
    matched = 0
    for item in pred:
        index = next((i for i, candidate in enumerate(unmatched) if item == candidate or (len(item) > 18 and item in candidate) or (len(candidate) > 18 and candidate in item)), None)
        if index is not None:
            matched += 1
            unmatched.pop(index)
    tp, fp, fn = matched, len(pred) - matched, len(unmatched)
    precision = tp / (tp + fp) if tp + fp else (1.0 if not expected else 0.0)
    recall = tp / (tp + fn) if tp + fn else (1.0 if not expected else 0.0)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1,
            "matched": matched, "expected_count": len(expected), "predicted_count": len(pred)}


def _numbers(text: Any) -> set[str]:
    values = set()
    for raw in _NUMBER.findall(str(text or "")):
        cleaned = raw.replace(",", ".").replace(" ", "").casefold()
        values.add(cleaned)
    return values


def evaluate_analysis(gold: dict[str, Any], prediction: dict[str, Any], aliases: dict[str, str] | None = None) -> dict[str, Any]:
    """확인된 gold 필드만 점수화하며 자동 의미 판정을 주장하지 않습니다."""
    aliases = aliases or {}
    fields: dict[str, Any] = {}
    aggregate = Counter()
    numeric_aggregate = Counter()
    eligible_fields = 0
    for field in FIELDS:
        expected, predicted = _items(gold.get(field)), _items(prediction.get(field))
        if not expected:
            fields[field] = {"status": "excluded_unverified_or_empty_gold", "metrics": None}
            continue
        eligible_fields += 1
        metric = _overlap(expected, predicted, aliases)
        numeric_gold = set().union(*(_numbers(item) for item in expected))
        numeric_pred = set().union(*(_numbers(item) for item in predicted))
        numeric_metric = _overlap(sorted(numeric_gold), sorted(numeric_pred), {}) if numeric_gold else None
        if numeric_metric:
            numeric_aggregate.update({key: numeric_metric[key] for key in ("tp", "fp", "fn")})
        fields[field] = {"status": "scored_lexical_proxy", "metrics": metric,
                         "gold_numbers": sorted(numeric_gold), "predicted_numbers": sorted(numeric_pred),
                         "numeric_metrics": numeric_metric}
        aggregate.update({key: metric[key] for key in ("tp", "fp", "fn")})
    precision = aggregate["tp"] / (aggregate["tp"] + aggregate["fp"]) if aggregate["tp"] + aggregate["fp"] else None
    recall = aggregate["tp"] / (aggregate["tp"] + aggregate["fn"]) if aggregate["tp"] + aggregate["fn"] else None
    f1 = 2 * precision * recall / (precision + recall) if precision is not None and recall is not None and precision + recall else None
    numeric_precision = numeric_aggregate["tp"] / (numeric_aggregate["tp"] + numeric_aggregate["fp"]) if numeric_aggregate["tp"] + numeric_aggregate["fp"] else None
    numeric_recall = numeric_aggregate["tp"] / (numeric_aggregate["tp"] + numeric_aggregate["fn"]) if numeric_aggregate["tp"] + numeric_aggregate["fn"] else None
    numeric_f1 = 2 * numeric_precision * numeric_recall / (numeric_precision + numeric_recall) if numeric_precision is not None and numeric_recall is not None and numeric_precision + numeric_recall else None
    total_predicted = sum(fields[field]["metrics"]["predicted_count"] for field in FIELDS
                          if fields[field]["status"] == "scored_lexical_proxy")
    false_positive = aggregate["fp"]
    return {
        "fields": fields,
        "aggregate": {"tp": aggregate["tp"], "fp": aggregate["fp"], "fn": aggregate["fn"],
                      "precision": precision, "recall": recall, "f1": f1,
                      "hallucination_rate_lexical_proxy": false_positive / total_predicted if total_predicted else None,
                      "eligible_fields": eligible_fields, "total_predicted_items": total_predicted},
        "numeric_aggregate": {"tp": numeric_aggregate["tp"], "fp": numeric_aggregate["fp"], "fn": numeric_aggregate["fn"],
                              "precision": numeric_precision,"recall": numeric_recall,"f1": numeric_f1},
        "json_valid": isinstance(prediction, dict) and all(field in prediction for field in FIELDS),
        "citation_string_match": _citation_match(prediction),
        "semantic_evaluation": "human_review_required",
    }


def _citation_match(prediction: dict[str, Any], source_text: str | None = None) -> dict[str, Any]:
    evidence = prediction.get("evidence") or []
    valid = [item for item in evidence if isinstance(item, dict) and _norm(item.get("quote"))]
    if source_text is None:
        return {"status": "not_testable_without_source_text", "evidence_count": len(valid), "matched_count": None}
    normalized_source = _norm(source_text)
    matched = sum(_norm(item["quote"]) in normalized_source for item in valid)
    return {"status": "checked", "evidence_count": len(valid), "matched_count": matched,
            "unmatched_count": len(valid) - matched, "match_rate": matched / len(valid) if valid else None}


def _is_analysis_json_valid(value: Any) -> bool:
    if not isinstance(value, dict) or set(value) != set(ANALYSIS_FIELDS):
        return False
    if any(not isinstance(value.get(field), str) for field in STRING_FIELDS):
        return False
    if any(not isinstance(value.get(field), list) or any(not isinstance(item, str) for item in value[field]) for field in LIST_FIELDS):
        return False
    if not isinstance(value.get("evidence"), list):
        return False
    return all(isinstance(item, dict) and isinstance(item.get("field"), str) and isinstance(item.get("quote"), str)
               for item in value["evidence"])


class QualityEvaluationStore:
    """기존 SQLite와 별도 추가 테이블로 골드셋, 평가 및 사람 판정을 저장합니다."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript("""
        CREATE TABLE IF NOT EXISTS analysis_gold_sets (
            gold_id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
            scope TEXT NOT NULL, split TEXT NOT NULL CHECK(split IN ('development','evaluation')),
            gold_json TEXT NOT NULL, annotator TEXT NOT NULL DEFAULT '', source_reference TEXT NOT NULL DEFAULT '',
            topic_area TEXT NOT NULL DEFAULT '', field_references_json TEXT NOT NULL DEFAULT '{}',
            verified INTEGER NOT NULL DEFAULT 0 CHECK(verified IN (0,1)), version INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL, UNIQUE(paper_id, scope, split)
        );
        CREATE TABLE IF NOT EXISTS quality_evaluation_runs (
            run_id TEXT PRIMARY KEY, evaluator_type TEXT NOT NULL CHECK(evaluator_type IN ('automatic','human')),
            split TEXT NOT NULL, settings_json TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS quality_evaluation_items (
            item_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES quality_evaluation_runs(run_id) ON DELETE CASCADE,
            paper_id TEXT NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE, model TEXT NOT NULL,
            analysis_scope TEXT NOT NULL, analysis_json TEXT NOT NULL, metrics_json TEXT NOT NULL,
            metadata_json TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_quality_items_run ON quality_evaluation_items(run_id, paper_id, model);
        CREATE TABLE IF NOT EXISTS analysis_gold_revisions (
            gold_id TEXT NOT NULL REFERENCES analysis_gold_sets(gold_id) ON DELETE CASCADE,
            version INTEGER NOT NULL, gold_json TEXT NOT NULL, annotator TEXT NOT NULL DEFAULT '',
            source_reference TEXT NOT NULL DEFAULT '', verified INTEGER NOT NULL CHECK(verified IN (0,1)),
            topic_area TEXT NOT NULL DEFAULT '', field_references_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL, PRIMARY KEY(gold_id,version)
        );
        CREATE TABLE IF NOT EXISTS quality_human_judgments (
            item_id TEXT NOT NULL REFERENCES quality_evaluation_items(item_id) ON DELETE CASCADE,
            field TEXT NOT NULL, verdict TEXT NOT NULL CHECK(verdict IN ('supported','partially_supported','unsupported','not_applicable')),
            reviewer TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', error_type TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
            PRIMARY KEY(item_id, field)
        );
        """)
        columns = {row["name"] for row in self.connection.execute("PRAGMA table_info(quality_human_judgments)")}
        if "error_type" not in columns:
            self.connection.execute("ALTER TABLE quality_human_judgments ADD COLUMN error_type TEXT NOT NULL DEFAULT ''")
        for table in ("analysis_gold_sets", "analysis_gold_revisions"):
            existing = {row["name"] for row in self.connection.execute(f"PRAGMA table_info({table})")}
            if "topic_area" not in existing:
                self.connection.execute(f"ALTER TABLE {table} ADD COLUMN topic_area TEXT NOT NULL DEFAULT ''")
            if "field_references_json" not in existing:
                self.connection.execute(f"ALTER TABLE {table} ADD COLUMN field_references_json TEXT NOT NULL DEFAULT '{{}}'")
        self.connection.commit()

    def save_gold(self, paper_id: str, gold: dict[str, Any], scope: str, split: str,
                  annotator: str = "", source_reference: str = "", verified: bool = False,
                  topic_area: str = "", field_references: dict[str, str] | None = None) -> str:
        if split not in {"development", "evaluation"}:
            raise ValueError("split은 development 또는 evaluation이어야 합니다.")
        if scope not in {"abstract", "full_text"}:
            raise ValueError("scope은 abstract 또는 full_text이어야 합니다.")
        if any(key not in FIELDS for key in gold):
            raise ValueError("골드셋에 허용되지 않은 필드가 있습니다.")
        if any(not isinstance(value,str) and (not isinstance(value,list) or any(not isinstance(item,str) for item in value)) for value in gold.values()):
            raise ValueError("골드셋 항목은 문자열 또는 문자열 목록이어야 합니다.")
        field_references = field_references or {}
        if any(key not in FIELDS or not isinstance(value, str) for key, value in field_references.items()):
            raise ValueError("필드별 원문 근거는 허용된 필드의 문자열이어야 합니다.")
        existing = self.connection.execute("SELECT gold_id,version FROM analysis_gold_sets WHERE paper_id=? AND scope=? AND split=?", (paper_id, scope, split)).fetchone()
        gold_id = existing["gold_id"] if existing else str(uuid.uuid4())
        version = existing["version"] + 1 if existing else 1
        self.connection.execute("""INSERT INTO analysis_gold_sets
          (gold_id,paper_id,scope,split,gold_json,annotator,source_reference,topic_area,field_references_json,verified,version,updated_at)
          VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(paper_id,scope,split) DO UPDATE SET
          gold_json=excluded.gold_json,annotator=excluded.annotator,source_reference=excluded.source_reference,
          topic_area=excluded.topic_area,field_references_json=excluded.field_references_json,
          verified=excluded.verified,version=excluded.version,updated_at=excluded.updated_at""",
          (gold_id,paper_id,scope,split,json.dumps(gold,ensure_ascii=False,sort_keys=True),annotator,source_reference,
           topic_area,json.dumps(field_references,ensure_ascii=False,sort_keys=True),int(verified),version,_now()))
        self.connection.execute("""INSERT INTO analysis_gold_revisions
          (gold_id,version,gold_json,annotator,source_reference,verified,topic_area,field_references_json,updated_at)
          VALUES (?,?,?,?,?,?,?,?,?)""",
          (gold_id,version,json.dumps(gold,ensure_ascii=False,sort_keys=True),annotator,source_reference,int(verified),
           topic_area,json.dumps(field_references,ensure_ascii=False,sort_keys=True),_now()))
        self.connection.commit()
        return gold_id

    def gold_sets(self, split: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM analysis_gold_sets" + (" WHERE split=?" if split else "") + " ORDER BY updated_at DESC"
        rows = self.connection.execute(sql, (split,) if split else ()).fetchall()
        return [{**dict(row), "gold": json.loads(row["gold_json"]),
                 "field_references": json.loads(row["field_references_json"] or "{}") } for row in rows]

    def gold_revisions(self, gold_id: str) -> list[dict[str, Any]]:
        """골드 정답 편집 이력을 오래된 순서로 반환합니다."""
        rows=self.connection.execute("SELECT * FROM analysis_gold_revisions WHERE gold_id=? ORDER BY version",(gold_id,)).fetchall()
        return [{**dict(row),"gold":json.loads(row["gold_json"]),
                 "field_references":json.loads(row["field_references_json"] or "{}")} for row in rows]

    def start_run(self, split: str = "evaluation", settings: dict[str, Any] | None = None) -> str:
        run_id = str(uuid.uuid4())
        self.connection.execute("INSERT INTO quality_evaluation_runs VALUES (?,?,?,?,?)", (run_id,"automatic",split,json.dumps(settings or {},ensure_ascii=False,sort_keys=True),_now()))
        self.connection.commit()
        return run_id

    def add_result(self, run_id: str, paper_id: str, model: str, scope: str, prediction: dict[str, Any],
                   metrics: dict[str, Any], metadata: dict[str, Any]) -> str:
        item_id = str(uuid.uuid4())
        self.connection.execute("INSERT INTO quality_evaluation_items VALUES (?,?,?,?,?,?,?,?,?)",
          (item_id,run_id,paper_id,model,scope,json.dumps(prediction,ensure_ascii=False,sort_keys=True),json.dumps(metrics,ensure_ascii=False,sort_keys=True),json.dumps(metadata,ensure_ascii=False,sort_keys=True),_now()))
        self.connection.commit()
        return item_id

    def set_human_judgment(self, item_id: str, field: str, verdict: str, reviewer: str = "", note: str = "", error_type: str = "") -> None:
        if verdict not in VERDICTS:
            raise ValueError("허용되지 않은 사람 평가입니다.")
        self.connection.execute("""INSERT INTO quality_human_judgments
          (item_id,field,verdict,reviewer,note,error_type,updated_at) VALUES (?,?,?,?,?,?,?)
          ON CONFLICT(item_id,field) DO UPDATE SET verdict=excluded.verdict,reviewer=excluded.reviewer,
          note=excluded.note,error_type=excluded.error_type,updated_at=excluded.updated_at""", (item_id,field,verdict,reviewer,note,error_type,_now()))
        self.connection.commit()

    def items(self, run_id: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM quality_evaluation_items" + (" WHERE run_id=?" if run_id else "") + " ORDER BY created_at DESC"
        rows = self.connection.execute(sql,(run_id,) if run_id else ()).fetchall()
        output=[]
        for row in rows:
            item=dict(row); item["prediction"]=json.loads(item.pop("analysis_json")); item["metrics"]=json.loads(item.pop("metrics_json")); item["metadata"]=json.loads(item.pop("metadata_json"))
            item["human_judgments"]=[dict(j) for j in self.connection.execute("SELECT field,verdict,reviewer,note,error_type,updated_at FROM quality_human_judgments WHERE item_id=?",(row["item_id"],)).fetchall()]
            output.append(item)
        return output


def run_evaluation(store: QualityEvaluationStore, analyses: Iterable[dict[str, Any]], split: str = "evaluation",
                   aliases: dict[str, str] | None = None, settings: dict[str, Any] | None = None) -> tuple[str, list[dict[str, Any]]]:
    """사람 검증된 골드셋에 해당하는 분석 결과만 평가하고 대응 비교 자료를 저장합니다."""
    # 사람 검증 표시만으로는 충분하지 않습니다. 최소 한 필드에 실제 정답이
    # 입력된 골드셋만 공식 평가 분모에 포함합니다.
    golds = {(row["paper_id"], row["scope"]): row for row in store.gold_sets(split)
             if row["verified"] and any(_items(row["gold"].get(field)) for field in FIELDS)}
    if not golds:
        raise ValueError("평가 분할에 사람 확인을 마친 골드셋이 없습니다. 점수 계산을 시작하지 않았습니다.")
    evaluation_settings = {**(settings or {}),"evaluator_version":EVALUATOR_VERSION}
    run_id=store.start_run(split,evaluation_settings)
    results=[]
    for record in analyses:
        paper_id=record.get("paper_id") or record.get("analysis_metadata",{}).get("paper_id")
        analysis=record.get("analysis") or record.get("summary")
        meta=record.get("analysis_metadata",{})
        scope=str(record.get("analysis_scope") or meta.get("analysis_scope") or "abstract").replace("full_text_map_reduce","full_text")
        gold=golds.get((paper_id,scope))
        status = record.get("status", "completed")
        if not paper_id or not gold or status in {"not_installed", "insufficient_memory", "pending"}:
            continue
        prediction = analysis if isinstance(analysis,dict) else {}
        metrics=evaluate_analysis(gold["gold"],prediction,aliases)
        metrics["json_valid"] = _is_analysis_json_valid(analysis)
        paper_record = record.get("paper") or {}
        source_text = paper_record.get("abstract") if scope == "abstract" else paper_record.get("full_text")
        parser_version = meta.get("parser_version", record.get("parser_version"))
        if scope == "full_text" and not source_text:
            table = store.connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_documents'").fetchone()
            if table:
                parsed_row = store.connection.execute("SELECT parsed_json,parser_version FROM paper_documents WHERE paper_id=? AND status='parsed' ORDER BY updated_at DESC LIMIT 1", (paper_id,)).fetchone()
                if parsed_row and parsed_row["parsed_json"]:
                    parsed = json.loads(parsed_row["parsed_json"])
                    source_text = parsed.get("full_text", "")
                    parser_version = parser_version or parsed_row["parser_version"]
        metrics["citation_string_match"] = _citation_match(prediction, source_text if isinstance(source_text, str) and source_text else None)
        item_meta={**meta,**record.get("metrics",{}),"evaluation_settings":evaluation_settings,
          "analysis_status":status,
          "generation_settings":meta.get("generation_settings",record.get("generation_settings","unknown_legacy_record")),
          "prompt_version":meta.get("prompt_version",record.get("prompt_version")),
          "model_tag":record.get("model") or meta.get("model"),
          "model_digest":record.get("model_version") or meta.get("model_digest"),
          "model_version":record.get("model_version") or meta.get("model_version") or "unknown_legacy_record",
          "parser_version":parser_version,
          "gold_id":gold["gold_id"],"gold_version":gold["version"],"gold_snapshot":gold["gold"],"gold_verified":True,
          "evaluator_version":EVALUATOR_VERSION,"input_sha256":meta.get("analysis_input_sha256",record.get("input_sha256"))}
        item_id=store.add_result(run_id,paper_id,str(record.get("model") or meta.get("model") or "unknown"),scope,prediction,metrics,item_meta)
        results.append({"item_id":item_id,"paper_id":paper_id,"model":record.get("model") or meta.get("model"),"scope":scope,"metrics":metrics,"metadata":item_meta})
    return run_id,results


def load_benchmark_jsonl(path: str | Path, database: Any) -> list[dict[str, Any]]:
    """기존 모델 벤치마크를 논문 ID로 연결해 평가 입력으로 읽습니다."""
    papers=[]
    total=database.count_papers()
    for offset in range(0,total,1000):
        papers.extend(database.list_papers(limit=min(1000,total-offset),offset=offset))
    by_doi={normalize_doi(p.get("doi")):p for p in papers if p.get("doi")}
    by_title={normalize_title(p.get("title")):p for p in papers if p.get("title")}
    records=[]
    with Path(path).open("r",encoding="utf-8") as handle:
        for line_number,line in enumerate(handle,1):
            if not line.strip(): continue
            try: value=json.loads(line)
            except json.JSONDecodeError as exc: raise ValueError(f"벤치마크 JSONL {line_number}행이 유효한 JSON이 아닙니다.") from exc
            paper=value.get("paper") or {}
            doi=normalize_doi(paper.get("doi"))
            matched=by_doi.get(doi) or by_title.get(normalize_title(paper.get("title")))
            if not matched: continue
            records.append({**value,"paper":{**paper,"abstract":matched.get("abstract", ""),"full_text":matched.get("full_text", "")},
                "paper_id":matched["paper_id"],"analysis":value.get("summary"),
                "analysis_scope":value.get("analysis_scope", "abstract"),"status":value.get("status"),
                "analysis_metadata":{"paper_id":matched["paper_id"],"model":value.get("model"),
                  "prompt_version":value.get("prompt_version"),"analysis_scope":value.get("analysis_scope","abstract"),
                  "analysis_input_sha256":value.get("input_sha256"),"parser_version":value.get("parser_version")}})
    return records


def aggregate_by_model(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """논문별 대응 결과와 거시 평균을 함께 계산합니다."""
    groups: dict[str,list[dict[str,Any]]]={}
    for item in items: groups.setdefault(item["model"],[]).append(item)
    key_sets=[{(r["paper_id"],r["analysis_scope"]) for r in rows} for rows in groups.values()]
    paired_keys=set.intersection(*key_sets) if key_sets else set()
    out=[]
    for model,rows in sorted(groups.items()):
        paired_rows=[r for r in rows if (r["paper_id"],r["analysis_scope"]) in paired_keys]
        values=[r["metrics"]["aggregate"] for r in paired_rows]
        numeric_values=[r["metrics"].get("numeric_aggregate",{}) for r in paired_rows]
        scored=[v for v in values if v.get("f1") is not None]
        out.append({"model":model,"paper_count":len(rows),"paired_paper_count":len(paired_rows),"macro_precision":sum(v["precision"] for v in scored if v["precision"] is not None)/max(1,sum(v["precision"] is not None for v in scored)),
          "macro_recall":sum(v["recall"] for v in scored if v["recall"] is not None)/max(1,sum(v["recall"] is not None for v in scored)),
          "macro_f1":sum(v["f1"] for v in scored)/len(scored) if scored else None,
          "numeric_macro_precision":_mean([v.get("precision") for v in numeric_values]),
          "numeric_macro_recall":_mean([v.get("recall") for v in numeric_values]),
          "numeric_macro_f1":_mean([v.get("f1") for v in numeric_values]),
          "macro_hallucination_rate_lexical_proxy":sum(v["hallucination_rate_lexical_proxy"] for v in scored if v["hallucination_rate_lexical_proxy"] is not None)/max(1,sum(v["hallucination_rate_lexical_proxy"] is not None for v in scored)),
          "json_valid_rate":sum(bool(r["metrics"].get("json_valid")) for r in paired_rows)/len(paired_rows) if paired_rows else None,
          "mean_seconds":_mean([r["metadata"].get("total_time_seconds") for r in paired_rows]),
          "mean_tokens_per_second":_mean([r["metadata"].get("generated_tokens_per_second") for r in paired_rows]),
          "mean_memory_bytes":_mean([r["metadata"].get("model_memory_bytes") for r in paired_rows])})
    return out


def _mean(values: list[Any]) -> float | None:
    valid=[float(v) for v in values if isinstance(v,(int,float))]
    return sum(valid)/len(valid) if valid else None


def export_evaluation(items: list[dict[str, Any]], output_dir: str | Path, run_id: str) -> tuple[Path,Path]:
    """평가 결과를 CSV와 Markdown으로 저장합니다."""
    folder=Path(output_dir); folder.mkdir(parents=True,exist_ok=True)
    csv_path=folder/f"quality_evaluation_{run_id[:8]}.csv"; md_path=folder/f"quality_evaluation_{run_id[:8]}.md"
    rows=[]
    for item in items:
        agg=item["metrics"]["aggregate"]
        human_counts=Counter(j["verdict"] for j in item.get("human_judgments",[]))
        error_counts=Counter(j.get("error_type") or j["verdict"] for j in item.get("human_judgments",[]))
        rows.append({"paper_id":item["paper_id"],"model":item["model"],"scope":item["analysis_scope"],**agg,
          **{f"numeric_{key}":value for key,value in item["metrics"].get("numeric_aggregate",{}).items()},
          "json_valid":item["metrics"]["json_valid"],"citation_status":item["metrics"]["citation_string_match"]["status"],
          "citation_match_rate":item["metrics"]["citation_string_match"].get("match_rate"),
          "total_time_seconds":item["metadata"].get("total_time_seconds"),"tokens_per_second":item["metadata"].get("generated_tokens_per_second"),
          "memory_bytes":item["metadata"].get("model_memory_bytes"),"prompt_version":item["metadata"].get("prompt_version"),
          "generation_settings":json.dumps(item["metadata"].get("generation_settings"),ensure_ascii=False,sort_keys=True),
          "parser_version":item["metadata"].get("parser_version"),"model_tag":item["metadata"].get("model_tag"),
          "model_digest":item["metadata"].get("model_digest"),"model_version":item["metadata"].get("model_version"),
          "analysis_status":item["metadata"].get("analysis_status"),"evaluator_version":item["metadata"].get("evaluator_version")})
        rows[-1].update({"human_supported":human_counts["supported"],"human_partially_supported":human_counts["partially_supported"],
                         "human_unsupported":human_counts["unsupported"],"human_error_types":json.dumps(error_counts,ensure_ascii=False,sort_keys=True)})
    fields=list(dict.fromkeys(key for row in rows for key in row))
    with csv_path.open("w",encoding="utf-8-sig",newline="") as handle:
        writer=csv.DictWriter(handle,fieldnames=fields); writer.writeheader(); writer.writerows(rows)
    lines=["# 논문 분석 품질 평가", "", "자동 문자열/동의어 비교는 의미 평가가 아니라 보수적 proxy입니다. 인용 검사는 원문 텍스트가 제공된 경우만 수행합니다.", "", "| 논문 ID | 모델 | P | R | F1 | 수치 F1 | 환각 proxy | 인용 일치 | JSON | 초 | tok/s |", "|---|---|---:|---:|---:|---:|---:|---:|---|---:|---:|"]
    for r in rows: lines.append(f"| {r['paper_id']} | {r['model']} | {_fmt(r.get('precision'))} | {_fmt(r.get('recall'))} | {_fmt(r.get('f1'))} | {_fmt(r.get('numeric_f1'))} | {_fmt(r.get('hallucination_rate_lexical_proxy'))} | {_fmt(r.get('citation_match_rate'))} | {'valid' if r['json_valid'] else 'invalid'} | {_fmt(r.get('total_time_seconds'))} | {_fmt(r.get('tokens_per_second'))} |")
    lines += ["", "## 공통 논문 기준 모델별 거시 평균", "", "| 모델 | 공통 논문 수 | P | R | F1 | 수치 F1 | JSON 유효율 | 평균 초 | 평균 tok/s |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for summary in aggregate_by_model(items):
        lines.append(f"| {summary['model']} | {summary['paired_paper_count']} | {_fmt(summary['macro_precision'])} | {_fmt(summary['macro_recall'])} | {_fmt(summary['macro_f1'])} | {_fmt(summary['numeric_macro_f1'])} | {_fmt(summary['json_valid_rate'])} | {_fmt(summary['mean_seconds'])} | {_fmt(summary['mean_tokens_per_second'])} |")
    human_error_counts=Counter(j.get("error_type") or j["verdict"] for item in items for j in item.get("human_judgments",[]))
    lines += ["", "## 사람 검토 오류 유형 빈도", "", "사람이 저장한 판정만 집계하며 자동 문자열 점수와 섞지 않습니다.", ""]
    lines.extend(f"- `{error_type}`: {count}" for error_type,count in sorted(human_error_counts.items()))
    if not human_error_counts:
        lines.append("- 아직 사람 판정이 없습니다.")
    lines += ["", f"Evaluator: `{EVALUATOR_VERSION}`. 의미적 근거 일치와 오류 유형은 사람 판정 테이블에서 별도로 집계해야 합니다.", ""]
    md_path.write_text("\n".join(lines),encoding="utf-8")
    return csv_path,md_path


def _fmt(value: Any) -> str:
    return "N/A" if value is None else f"{float(value):.3f}"
