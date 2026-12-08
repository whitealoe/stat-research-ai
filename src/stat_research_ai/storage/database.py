"""SQLite 기반 논문 저장소와 검색·관련성·사용자 상태 관리."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from stat_research_ai.sources.openalex import normalize_doi, normalize_title, reconstruct_abstract


class DatabaseError(RuntimeError):
    """논문 데이터베이스 작업 오류."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _value(paper: dict[str, Any], *names: str) -> Any:
    for name in names:
        item = paper.get(name)
        if item not in (None, ""):
            return item
    return None


class ResearchDatabase:
    """논문을 DOI·정규화 제목으로 병합하고 검색·상태·관련성을 관리합니다.

    DOI가 있으면 DOI를 우선 식별자로 사용합니다. DOI가 없는 레코드는 제목을
    보조 식별자로 사용하며, 서로 다른 DOI를 가진 같은 제목의 논문은 합치지 않습니다.
    """

    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path, timeout=30)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA busy_timeout = 30000")
        self.connection.execute("PRAGMA journal_mode = WAL")
        self._initialize_schema()

    def _initialize_schema(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS papers (
                paper_id TEXT PRIMARY KEY,
                doi TEXT,
                doi_norm TEXT UNIQUE,
                title TEXT NOT NULL DEFAULT '',
                title_norm TEXT NOT NULL DEFAULT '',
                authors TEXT NOT NULL DEFAULT '',
                publication_date TEXT NOT NULL DEFAULT '',
                publication_year TEXT NOT NULL DEFAULT '',
                journal TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT '',
                paper_type TEXT NOT NULL DEFAULT '',
                abstract TEXT NOT NULL DEFAULT '',
                full_text TEXT NOT NULL DEFAULT '',
                landing_page_url TEXT NOT NULL DEFAULT '',
                pdf_url TEXT NOT NULL DEFAULT '',
                relevance_score REAL CHECK(relevance_score IS NULL OR (relevance_score >= 0 AND relevance_score <= 1)),
                relevance_model TEXT NOT NULL DEFAULT '',
                is_favorite INTEGER NOT NULL DEFAULT 0 CHECK(is_favorite IN (0, 1)),
                is_read INTEGER NOT NULL DEFAULT 0 CHECK(is_read IN (0, 1)),
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_papers_title_norm ON papers(title_norm);
            CREATE INDEX IF NOT EXISTS idx_papers_publication_date ON papers(publication_date);

            CREATE TABLE IF NOT EXISTS paper_identifiers (
                source TEXT NOT NULL,
                external_id TEXT NOT NULL,
                paper_id TEXT NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
                PRIMARY KEY(source, external_id)
            );
            CREATE INDEX IF NOT EXISTS idx_paper_identifiers_paper ON paper_identifiers(paper_id);

            CREATE TABLE IF NOT EXISTS search_runs (
                search_run_id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                query_json TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('running', 'completed', 'failed')),
                result_count INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                export_status TEXT NOT NULL DEFAULT 'not_requested' CHECK(export_status IN ('not_requested', 'pending', 'completed', 'failed')),
                export_path TEXT,
                export_error TEXT,
                started_at TEXT NOT NULL,
                completed_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_search_runs_started ON search_runs(started_at DESC);

            CREATE TABLE IF NOT EXISTS search_results (
                search_run_id TEXT NOT NULL REFERENCES search_runs(search_run_id) ON DELETE CASCADE,
                paper_id TEXT NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
                result_rank INTEGER NOT NULL,
                matched_keywords_json TEXT NOT NULL DEFAULT '[]',
                paper_json TEXT NOT NULL DEFAULT '{}',
                PRIMARY KEY(search_run_id, paper_id),
                UNIQUE(search_run_id, result_rank)
            );

            CREATE TABLE IF NOT EXISTS relevance_assessments (
                assessment_id INTEGER PRIMARY KEY AUTOINCREMENT,
                paper_id TEXT NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
                model TEXT NOT NULL,
                input_sha256 TEXT NOT NULL DEFAULT '',
                score REAL NOT NULL CHECK(score >= 0 AND score <= 1),
                explanation TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(paper_id, model, input_sha256)
            );
            CREATE INDEX IF NOT EXISTS idx_relevance_score ON papers(relevance_score DESC);

            -- 출처별 원문 메타데이터를 통합 논문 레코드와 별도로 보존합니다.
            CREATE TABLE IF NOT EXISTS paper_sources (
                source TEXT NOT NULL,
                external_id TEXT NOT NULL DEFAULT '',
                paper_id TEXT NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
                metadata_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(source, external_id, paper_id)
            );
            CREATE INDEX IF NOT EXISTS idx_paper_sources_paper ON paper_sources(paper_id);

            CREATE TABLE IF NOT EXISTS search_source_runs (
                source_run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                search_run_id TEXT NOT NULL REFERENCES search_runs(search_run_id) ON DELETE CASCADE,
                source TEXT NOT NULL,
                keyword TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('completed','failed')),
                result_count INTEGER NOT NULL DEFAULT 0,
                api_calls INTEGER NOT NULL DEFAULT 0,
                retries INTEGER NOT NULL DEFAULT 0,
                weight REAL NOT NULL DEFAULT 1,
                elapsed_seconds REAL NOT NULL DEFAULT 0,
                error TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(search_run_id, source, keyword)
            );
            CREATE TABLE IF NOT EXISTS paper_relationships (
                relationship_id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_paper_id TEXT NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
                target_paper_id TEXT REFERENCES papers(paper_id) ON DELETE SET NULL,
                relationship_type TEXT NOT NULL,
                target_identifier TEXT NOT NULL,
                evidence TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'candidate',
                UNIQUE(source_paper_id, relationship_type, target_identifier)
            );
            CREATE TABLE IF NOT EXISTS relevance_assessment_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                paper_id TEXT NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
                query_hash TEXT NOT NULL,
                model TEXT NOT NULL,
                cache_key TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL,
                overall_score REAL,
                coverage REAL NOT NULL DEFAULT 0,
                assessment_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS relevance_assessment_items (
                run_id INTEGER NOT NULL REFERENCES relevance_assessment_runs(run_id) ON DELETE CASCADE,
                criterion TEXT NOT NULL,
                score REAL,
                status TEXT NOT NULL,
                rationale TEXT NOT NULL DEFAULT '',
                evidence_json TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY(run_id, criterion)
            );
            CREATE TABLE IF NOT EXISTS paper_type_classifications (
                run_id INTEGER NOT NULL REFERENCES relevance_assessment_runs(run_id) ON DELETE CASCADE,
                paper_type TEXT NOT NULL,
                confidence REAL,
                rationale TEXT NOT NULL DEFAULT '',
                evidence_json TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY(run_id, paper_type)
            );
            CREATE TABLE IF NOT EXISTS user_relevance_labels (
                paper_id TEXT NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
                query_hash TEXT NOT NULL,
                relevant INTEGER NOT NULL CHECK(relevant IN (0,1)),
                created_at TEXT NOT NULL,
                PRIMARY KEY(paper_id, query_hash)
            );
            CREATE TABLE IF NOT EXISTS source_search_cache (
                cache_key TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                keyword TEXT NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        run_columns = {row["name"] for row in self.connection.execute("PRAGMA table_info(search_runs)")}
        for name, sql_type in (("export_status", "TEXT NOT NULL DEFAULT 'not_requested'"),
                               ("export_path", "TEXT"), ("export_error", "TEXT")):
            if name not in run_columns:
                self.connection.execute(f"ALTER TABLE search_runs ADD COLUMN {name} {sql_type}")
        result_columns = {row["name"] for row in self.connection.execute("PRAGMA table_info(search_results)")}
        if "paper_json" not in result_columns:
            self.connection.execute("ALTER TABLE search_results ADD COLUMN paper_json TEXT NOT NULL DEFAULT '{}'")
            self.connection.execute(
                """UPDATE search_results SET paper_json=(
                       SELECT metadata_json FROM papers WHERE papers.paper_id=search_results.paper_id
                   ) WHERE paper_json='{}'"""
            )
        # 기존 논문은 통합 메타데이터만 가지고 있으므로 알려진 기본 출처를 보존 테이블에 채웁니다.
        self.connection.execute(
            """INSERT OR IGNORE INTO paper_sources(source,external_id,paper_id,metadata_json,updated_at)
               SELECT p.source, COALESCE(i.external_id,''), p.paper_id, p.metadata_json, p.updated_at
               FROM papers p LEFT JOIN paper_identifiers i ON i.paper_id=p.paper_id AND i.source=p.source
               WHERE p.source IS NOT NULL AND p.source<>''"""
        )
        self.connection.commit()

    def _identifier_rows(self, paper: dict[str, Any]) -> list[tuple[str, str]]:
        """출처별 외부 ID를 표준 (출처, ID) 쌍으로 만듭니다."""

        identifiers: list[tuple[str, str]] = []
        records = [paper]
        metadata = paper.get("metadata")
        if isinstance(metadata, dict):
            records.append(metadata)
            source_metadata = metadata.get("source_metadata")
            if isinstance(source_metadata, dict):
                records.extend(value for value in source_metadata.values() if isinstance(value, dict))
        source_metadata = paper.get("source_metadata")
        if isinstance(source_metadata, dict):
            records.extend(value for value in source_metadata.values() if isinstance(value, dict))
        for record in records:
            openalex_id = _value(record, "openalex_id")
            raw_id = _value(record, "id")
            if openalex_id:
                identifiers.append(("openalex", str(openalex_id).strip().casefold()))
            elif raw_id and "openalex.org/" in str(raw_id).casefold():
                identifiers.append(("openalex", str(raw_id).strip().casefold()))
            for source, keys in (("pubmed", ("pmid", "pubmed_id")), ("arxiv", ("arxiv_id",))):
                value = _value(record, *keys)
                if value:
                    identifiers.append((source, str(value).strip().casefold()))
        return list(dict.fromkeys(identifiers))

    def _find_existing(self, doi_norm: str, title_norm: str, identifiers: list[tuple[str, str]]) -> sqlite3.Row | None:
        if doi_norm:
            row = self.connection.execute("SELECT * FROM papers WHERE doi_norm = ?", (doi_norm,)).fetchone()
            if row:
                return row
        for source, external_id in identifiers:
            row = self.connection.execute(
                """SELECT p.* FROM paper_identifiers i JOIN papers p USING(paper_id)
                   WHERE i.source = ? AND i.external_id = ?""",
                (source, external_id),
            ).fetchone()
            if row and (not doi_norm or not row["doi_norm"] or row["doi_norm"] == doi_norm):
                return row
        incoming_is_preprint = any(source == "arxiv" for source, _ in identifiers)
        if title_norm and not incoming_is_preprint:
            matches = self.connection.execute(
                "SELECT p.* FROM papers p WHERE p.title_norm = ? AND NOT EXISTS "
                "(SELECT 1 FROM paper_identifiers i WHERE i.paper_id=p.paper_id AND i.source='arxiv') ORDER BY p.created_at, p.paper_id",
                (title_norm,),
            ).fetchall()
            for row in matches:
                # DOI가 다른 논문끼리는 제목이 같아도 병합하지 않습니다.
                if not doi_norm or not row["doi_norm"] or row["doi_norm"] == doi_norm:
                    return row
        return None

    def _upsert_paper(self, paper: dict[str, Any]) -> str:
        if not isinstance(paper, dict):
            raise DatabaseError("논문은 딕셔너리 형식이어야 합니다.")
        doi = _value(paper, "doi")
        doi_norm = normalize_doi(doi)
        title = str(_value(paper, "title", "display_name") or "").strip()
        title_norm = normalize_title(title)
        identifiers = self._identifier_rows(paper)
        metadata = paper.get("metadata") if isinstance(paper.get("metadata"), dict) else {}
        source_metadata_map = paper.get("source_metadata") or metadata.get("source_metadata") or {}
        for source_name, source_metadata in source_metadata_map.items():
            if isinstance(source_metadata, dict):
                for source, external_id in self._identifier_rows(source_metadata):
                    identifiers.append((source, external_id))
        identifiers = list(dict.fromkeys(identifiers))
        authors = _value(paper, "authors")
        if not authors and isinstance(paper.get("authorships"), list):
            names = []
            for authorship in paper["authorships"]:
                author = authorship.get("author") if isinstance(authorship, dict) else None
                if isinstance(author, dict) and author.get("display_name"):
                    names.append(str(author["display_name"]))
            authors = "; ".join(names)
        primary_location = paper.get("primary_location") or {}
        best_location = paper.get("best_oa_location") or {}
        source_info = primary_location.get("source") or {} if isinstance(primary_location, dict) else {}
        journal = _value(paper, "journal", "venue") or (
            source_info.get("display_name", "") if isinstance(source_info, dict) else ""
        )
        landing_page_url = _value(paper, "landing_page_url", "url") or (
            best_location.get("landing_page_url") or primary_location.get("landing_page_url", "")
            if isinstance(best_location, dict) and isinstance(primary_location, dict)
            else ""
        )
        pdf_url = _value(paper, "pdf_url") or (
            best_location.get("pdf_url", "") if isinstance(best_location, dict) else ""
        )
        abstract = _value(paper, "abstract") or reconstruct_abstract(paper.get("abstract_inverted_index"))
        existing = self._find_existing(doi_norm, title_norm, identifiers)
        now = _now()

        if existing:
            paper_id = str(existing["paper_id"])
            old_metadata = json.loads(existing["metadata_json"] or "{}")
            merged_metadata = {**old_metadata, **{k: v for k, v in paper.items() if v not in (None, "")}}
            values = {
                "doi": doi or existing["doi"],
                "doi_norm": doi_norm or existing["doi_norm"],
                "title": title or existing["title"],
                "title_norm": title_norm or existing["title_norm"],
                "authors": authors or existing["authors"],
                "publication_date": _value(paper, "publication_date", "date") or existing["publication_date"],
                "publication_year": str(_value(paper, "publication_year") or existing["publication_year"]),
                "journal": journal or existing["journal"],
                "source": _value(paper, "source") or existing["source"],
                "paper_type": _value(paper, "type", "paper_type") or existing["paper_type"],
                "abstract": abstract or existing["abstract"],
                "full_text": _value(paper, "full_text") or existing["full_text"],
                "landing_page_url": landing_page_url or existing["landing_page_url"],
                "pdf_url": pdf_url or existing["pdf_url"],
                "metadata_json": _json(merged_metadata),
                "updated_at": now,
                "paper_id": paper_id,
            }
            # DOI가 없던 레코드가 DOI를 얻으면 동일 내부 ID를 유지하며 DOI를 채웁니다.
            self.connection.execute(
                """UPDATE papers SET doi=:doi, doi_norm=:doi_norm, title=:title, title_norm=:title_norm,
                   authors=:authors, publication_date=:publication_date, publication_year=:publication_year,
                   journal=:journal, source=:source, paper_type=:paper_type, abstract=:abstract,
                   full_text=:full_text, landing_page_url=:landing_page_url, pdf_url=:pdf_url,
                   metadata_json=:metadata_json, updated_at=:updated_at WHERE paper_id=:paper_id""",
                values,
            )
        else:
            if doi_norm:
                identity_seed = f"doi:{doi_norm}"
            elif title_norm and not any(source == "arxiv" for source, _ in identifiers):
                identity_seed = f"title:{title_norm}"
            elif identifiers:
                identity_seed = f"{identifiers[0][0]}:{identifiers[0][1]}"
            else:
                raise DatabaseError("논문 식별에 DOI, 제목 또는 출처별 고유 ID가 필요합니다.")
            paper_id = "paper_" + hashlib.sha256(identity_seed.encode("utf-8")).hexdigest()[:32]
            self.connection.execute(
                """INSERT INTO papers (
                   paper_id, doi, doi_norm, title, title_norm, authors, publication_date,
                   publication_year, journal, source, paper_type, abstract, full_text,
                   landing_page_url, pdf_url, metadata_json, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    paper_id,
                    doi,
                    doi_norm or None,
                    title,
                    title_norm,
                    str(authors or ""),
                    str(_value(paper, "publication_date", "date") or ""),
                    str(_value(paper, "publication_year") or ""),
                    str(journal or ""),
                    str(_value(paper, "source") or ""),
                    str(_value(paper, "type", "paper_type") or ""),
                    str(abstract or ""),
                    str(_value(paper, "full_text") or ""),
                    str(landing_page_url or ""),
                    str(pdf_url or ""),
                    _json(paper),
                    now,
                    now,
                ),
            )

        for source, external_id in identifiers:
            self.connection.execute(
                "INSERT OR IGNORE INTO paper_identifiers(source, external_id, paper_id) VALUES (?, ?, ?)",
                (source, external_id, paper_id),
            )
        metadata = paper.get("metadata") if isinstance(paper.get("metadata"), dict) else {}
        provenance = paper.get("source_metadata") or metadata.get("source_metadata")
        provenance = provenance if isinstance(provenance, dict) else {}
        provenance = {**provenance, str(_value(paper, "source") or (identifiers[0][0] if identifiers else "unknown")): paper}
        for source_name, source_metadata in provenance.items():
            source_name = str(source_name).casefold()
            source_external_id = next((value for source, value in identifiers if source == source_name), "")
            self.connection.execute(
                """INSERT INTO paper_sources(source, external_id, paper_id, metadata_json, updated_at)
                   VALUES (?, ?, ?, ?, ?) ON CONFLICT(source, external_id, paper_id)
                   DO UPDATE SET metadata_json=excluded.metadata_json, updated_at=excluded.updated_at""",
                (source_name, source_external_id, paper_id, _json(source_metadata), _now()),
            )
        if doi_norm:
            self.connection.execute(
                """UPDATE paper_relationships SET target_paper_id=?,status='linked'
                   WHERE target_identifier=? AND status='candidate'""",
                (paper_id, doi_norm),
            )
        return paper_id

    def upsert_paper(self, paper: dict[str, Any]) -> str:
        """논문을 DOI·제목·출처 ID로 중복 판별해 추가 또는 보완합니다."""

        try:
            paper_id = self._upsert_paper(paper)
            self.connection.commit()
            return paper_id
        except (sqlite3.Error, ValueError, TypeError) as exc:
            self.connection.rollback()
            raise DatabaseError(f"논문 저장에 실패했습니다: {exc}") from exc

    def start_search(self, source: str, query: dict[str, Any]) -> str:
        """진행 중 상태의 검색 실행을 생성하고 검색 조건을 보존합니다."""

        search_run_id = str(uuid.uuid4())
        self.connection.execute(
            """INSERT INTO search_runs(search_run_id, source, query_json, status, export_status, started_at)
               VALUES (?, ?, ?, 'running', 'not_requested', ?)""",
            (search_run_id, source.strip().casefold(), _json(query), _now()),
        )
        self.connection.commit()
        return search_run_id

    def finish_search(
        self,
        search_run_id: str,
        papers: Iterable[dict[str, Any]] = (),
        status: str = "completed",
        error: str | None = None,
    ) -> int:
        """검색 성공 시 논문과 순위·키워드를 연결하고, 실패도 이력으로 남깁니다."""

        if status not in {"completed", "failed"}:
            raise DatabaseError("검색 완료 상태는 completed 또는 failed여야 합니다.")
        items = list(papers) if status == "completed" else []
        try:
            with self.connection:
                search = self.connection.execute(
                    "SELECT source FROM search_runs WHERE search_run_id = ?", (search_run_id,)
                ).fetchone()
                if not search:
                    raise DatabaseError(f"검색 실행 ID를 찾을 수 없습니다: {search_run_id}")
                for rank, paper in enumerate(items, start=1):
                    normalized_paper = dict(paper)
                    normalized_paper.setdefault("source", search["source"])
                    paper_id = self._upsert_paper(normalized_paper)
                    keywords = normalized_paper.get("matched_keywords", []) or []
                    if isinstance(keywords, str):
                        keywords = [part.strip() for part in keywords.split(";") if part.strip()]
                    self.connection.execute(
                        """INSERT INTO search_results(search_run_id, paper_id, result_rank, matched_keywords_json, paper_json)
                           VALUES (?, ?, ?, ?, ?)
                           ON CONFLICT(search_run_id, paper_id) DO UPDATE SET
                             result_rank=excluded.result_rank, matched_keywords_json=excluded.matched_keywords_json,
                             paper_json=excluded.paper_json""",
                        (search_run_id, paper_id, rank, _json(list(keywords)), _json(normalized_paper)),
                    )
                self.connection.execute(
                    """UPDATE search_runs SET status=?, result_count=?, error=?, completed_at=?,
                       export_status=CASE WHEN ?='completed' THEN 'pending' ELSE 'not_requested' END,
                       export_error=NULL, export_path=NULL
                       WHERE search_run_id=?""",
                    (status, len(items), error[:2000] if error else None, _now(), status, search_run_id),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"검색 이력 저장에 실패했습니다: {exc}") from exc
        return len(items)

    def mark_search_export(self, search_run_id: str, status: str, path: str | None = None,
                           error: str | None = None) -> None:
        """검색 실행과 별도로 CSV 내보내기 상태를 저장합니다."""
        if status not in {"pending", "completed", "failed"}:
            raise DatabaseError("내보내기 상태는 pending, completed 또는 failed여야 합니다.")
        cursor = self.connection.execute(
            "UPDATE search_runs SET export_status=?, export_path=?, export_error=? WHERE search_run_id=?",
            (status, path, error[:2000] if error else None, search_run_id),
        )
        self.connection.commit()
        if cursor.rowcount == 0:
            raise DatabaseError(f"검색 실행 ID를 찾을 수 없습니다: {search_run_id}")

    def search_export_rows(self, search_run_id: str) -> list[dict[str, Any]]:
        """검색 실행 당시 저장된 DB 메타데이터를 CSV 내보내기용으로 반환합니다."""
        rows = self.connection.execute(
            """SELECT r.paper_json, r.matched_keywords_json
               FROM search_results r JOIN papers p USING(paper_id)
               WHERE r.search_run_id=? ORDER BY r.result_rank""", (search_run_id,)
        ).fetchall()
        result = []
        for row in rows:
            paper = json.loads(row["paper_json"] or "{}")
            paper["matched_keywords"] = json.loads(row["matched_keywords_json"] or "[]")
            result.append(paper)
        return result

    def set_relevance(
        self,
        paper: dict[str, Any],
        score: float,
        model: str,
        explanation: str = "",
        input_sha256: str = "",
    ) -> str:
        """논문 관련성 점수(0~1)와 모델·설명을 중복 없이 저장합니다."""

        if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1:
            raise DatabaseError("관련성 점수는 0과 1 사이의 숫자여야 합니다.")
        try:
            with self.connection:
                paper_id = self._upsert_paper(paper)
                now = _now()
                self.connection.execute(
                    """INSERT INTO relevance_assessments
                       (paper_id, model, input_sha256, score, explanation, created_at)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(paper_id, model, input_sha256) DO UPDATE SET
                         score=excluded.score, explanation=excluded.explanation, created_at=excluded.created_at""",
                    (paper_id, model, input_sha256, float(score), explanation, now),
                )
                self.connection.execute(
                    "UPDATE papers SET relevance_score=?, relevance_model=?, updated_at=? WHERE paper_id=?",
                    (float(score), model, now, paper_id),
                )
            return paper_id
        except sqlite3.Error as exc:
            raise DatabaseError(f"관련성 점수 저장에 실패했습니다: {exc}") from exc

    def _set_flag(self, paper_id: str, column: str, enabled: bool) -> None:
        if column not in {"is_favorite", "is_read"}:
            raise DatabaseError("지원하지 않는 논문 상태입니다.")
        cursor = self.connection.execute(
            f"UPDATE papers SET {column}=?, updated_at=? WHERE paper_id=?",
            (int(bool(enabled)), _now(), paper_id),
        )
        self.connection.commit()
        if cursor.rowcount == 0:
            raise DatabaseError(f"논문 ID를 찾을 수 없습니다: {paper_id}")

    def set_favorite(self, paper_id: str, enabled: bool = True) -> None:
        """즐겨찾기 상태를 설정합니다."""

        self._set_flag(paper_id, "is_favorite", enabled)

    def set_read(self, paper_id: str, enabled: bool = True) -> None:
        """읽음 상태를 설정합니다."""

        self._set_flag(paper_id, "is_read", enabled)

    def get_paper(self, paper_id: str) -> dict[str, Any] | None:
        """내부 논문 ID로 메타데이터와 사용자 상태를 조회합니다."""

        row = self.connection.execute("SELECT * FROM papers WHERE paper_id=?", (paper_id,)).fetchone()
        if not row:
            return None
        result = dict(row)
        result["metadata"] = json.loads(result.pop("metadata_json"))
        return result

    def list_papers(
        self,
        favorite: bool | None = None,
        read: bool | None = None,
        limit: int = 100,
        offset: int = 0,
        source: str | None = None,
        paper_type: str | None = None,
        min_relevance: float | None = None,
        title_query: str | None = None,
        sort_by: str = "updated_at",
        descending: bool = True,
    ) -> list[dict[str, Any]]:
        """논문 목록을 사용자 상태·출처·유형·제목으로 거르고 정렬합니다."""

        if not 1 <= limit <= 1000 or offset < 0:
            raise DatabaseError("limit는 1~1000, offset은 0 이상이어야 합니다.")
        clauses, params = [], []
        if favorite is not None:
            clauses.append("is_favorite=?")
            params.append(int(favorite))
        if read is not None:
            clauses.append("is_read=?")
            params.append(int(read))
        if source:
            clauses.append("EXISTS (SELECT 1 FROM paper_sources ps WHERE ps.paper_id=papers.paper_id AND ps.source=?)")
            params.append(source.casefold())
        if paper_type:
            clauses.append("EXISTS (SELECT 1 FROM paper_type_classifications pt JOIN relevance_assessment_runs rr USING(run_id) WHERE rr.paper_id=papers.paper_id AND pt.paper_type=? AND rr.status IN ('completed','partial'))")
            params.append(paper_type)
        if min_relevance is not None:
            clauses.append("relevance_score >= ?")
            params.append(float(min_relevance))
        if title_query and title_query.strip():
            clauses.append("(title LIKE ? ESCAPE '\\' OR abstract LIKE ? ESCAPE '\\')")
            escaped = title_query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            params.extend((f"%{escaped}%", f"%{escaped}%"))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        sort_columns = {
            "updated_at": "updated_at",
            "publication_date": "publication_date",
            "relevance_score": "relevance_score",
            "title": "title COLLATE NOCASE",
        }
        if sort_by not in sort_columns:
            raise DatabaseError("지원하지 않는 논문 정렬 기준입니다.")
        direction = "DESC" if descending else "ASC"
        rows = self.connection.execute(
            f"SELECT * FROM papers{where} ORDER BY {sort_columns[sort_by]} {direction}, paper_id ASC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["metadata"] = json.loads(item.pop("metadata_json"))
            result.append(item)
        return result

    def record_source_run(self, search_run_id: str, source: str, keyword: str, *, status: str,
                          result_count: int = 0, api_calls: int = 0, retries: int = 0,
                          weight: float = 1, elapsed_seconds: float = 0, error: str | None = None) -> None:
        """출처×검색어 단위의 성공/실패와 실제 호출 횟수를 저장합니다."""
        self.connection.execute(
            """INSERT INTO search_source_runs(search_run_id,source,keyword,status,result_count,api_calls,retries,weight,elapsed_seconds,error,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(search_run_id,source,keyword) DO UPDATE SET
               status=excluded.status,result_count=excluded.result_count,api_calls=excluded.api_calls,
               retries=excluded.retries,weight=excluded.weight,elapsed_seconds=excluded.elapsed_seconds,error=excluded.error""",
            (search_run_id, source, keyword, status, result_count, api_calls, retries, weight,
             elapsed_seconds, error[:2000] if error else None, _now()))
        self.connection.commit()

    def source_history(self, search_run_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute("SELECT * FROM search_source_runs WHERE search_run_id=? ORDER BY source,keyword", (search_run_id,)).fetchall()
        return [dict(row) for row in rows]

    def get_source_cache(self, cache_key: str, ttl_hours: float = 24) -> list[dict[str, Any]] | None:
        """TTL 안의 출처 검색 결과가 있으면 API 재호출 없이 반환합니다."""
        row = self.connection.execute("SELECT result_json,created_at FROM source_search_cache WHERE cache_key=?", (cache_key,)).fetchone()
        if not row:
            return None
        try:
            created = datetime.fromisoformat(row["created_at"])
            age = (datetime.now(timezone.utc) - created.astimezone(timezone.utc)).total_seconds()
            if age > max(0, ttl_hours) * 3600:
                return None
            return json.loads(row["result_json"])
        except (ValueError, TypeError, json.JSONDecodeError):
            return None

    def put_source_cache(self, cache_key: str, source: str, keyword: str, papers: list[dict[str, Any]]) -> None:
        with self.connection:
            self.connection.execute("""INSERT INTO source_search_cache(cache_key,source,keyword,result_json,created_at)
                VALUES (?,?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET result_json=excluded.result_json,created_at=excluded.created_at""",
                (cache_key, source, keyword, _json(papers), _now()))

    def set_relevance_label(self, paper_id: str, query_hash: str, relevant: bool) -> None:
        """사용자의 주제별 관련/비관련 판정을 기준 라벨로 저장합니다."""
        with self.connection:
            self.connection.execute("""INSERT INTO user_relevance_labels(paper_id,query_hash,relevant,created_at) VALUES (?,?,?,?)
                ON CONFLICT(paper_id,query_hash) DO UPDATE SET relevant=excluded.relevant,created_at=excluded.created_at""",
                (paper_id, query_hash, int(relevant), _now()))

    def relevance_labels(self, query_hash: str) -> dict[str, bool]:
        rows = self.connection.execute("SELECT paper_id,relevant FROM user_relevance_labels WHERE query_hash=?", (query_hash,)).fetchall()
        return {row["paper_id"]: bool(row["relevant"]) for row in rows}

    def latest_relevance_assessment(self, paper_id: str) -> dict[str, Any] | None:
        row = self.connection.execute("""SELECT assessment_json,model,status,overall_score,coverage,created_at
            FROM relevance_assessment_runs WHERE paper_id=? ORDER BY created_at DESC,run_id DESC LIMIT 1""", (paper_id,)).fetchone()
        if not row:
            return None
        result = dict(row)
        result["assessment"] = json.loads(result.pop("assessment_json"))
        return result

    def paper_sources(self, paper_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute("SELECT source,external_id,metadata_json,updated_at FROM paper_sources WHERE paper_id=? ORDER BY source", (paper_id,)).fetchall()
        return [{**dict(row), "metadata": json.loads(row["metadata_json"])} for row in rows]

    def save_preprint_relation(self, source_paper_id: str, target_doi: str) -> None:
        """arXiv의 출판 DOI 주장을 후보 관계로 보존하며 논문을 합치지 않습니다."""
        doi_norm = normalize_doi(target_doi)
        if not doi_norm:
            return
        target = self.connection.execute("SELECT paper_id FROM papers WHERE doi_norm=?", (doi_norm,)).fetchone()
        with self.connection:
            self.connection.execute(
                """INSERT INTO paper_relationships(source_paper_id,target_paper_id,relationship_type,target_identifier,evidence,status)
                   VALUES (?,?,?,?,?,?) ON CONFLICT(source_paper_id,relationship_type,target_identifier)
                   DO UPDATE SET target_paper_id=excluded.target_paper_id,status=excluded.status""",
                (source_paper_id, target["paper_id"] if target else None, "preprint_of", doi_norm,
                 "arXiv API의 journal DOI 메타데이터", "linked" if target else "candidate"))

    def get_relevance_cache(self, cache_key: str) -> dict[str, Any] | None:
        row = self.connection.execute("SELECT * FROM relevance_assessment_runs WHERE cache_key=?", (cache_key,)).fetchone()
        if not row:
            return None
        result = dict(row)
        result["assessment"] = json.loads(result.pop("assessment_json"))
        return result

    def reweight_relevance(self, cache_key: str, overall_score: float | None, coverage: float,
                           assessment: dict[str, Any]) -> None:
        """가중치 변경 시 저장된 기준별 결과를 다시 합산하며 Ollama를 재호출하지 않습니다."""
        with self.connection:
            self.connection.execute("UPDATE relevance_assessment_runs SET overall_score=?,coverage=?,assessment_json=? WHERE cache_key=?",
                                    (overall_score, coverage, _json(assessment), cache_key))
            row = self.connection.execute("SELECT run_id,paper_id,model FROM relevance_assessment_runs WHERE cache_key=?", (cache_key,)).fetchone()
            if not row:
                return
            for item in assessment.get("criteria", []):
                self.connection.execute("""INSERT INTO relevance_assessment_items(run_id,criterion,score,status,rationale,evidence_json)
                    VALUES (?,?,?,?,?,?) ON CONFLICT(run_id,criterion) DO UPDATE SET score=excluded.score,status=excluded.status,rationale=excluded.rationale,evidence_json=excluded.evidence_json""",
                    (row["run_id"], item["criterion"], item.get("score"), item.get("status", "unknown"),
                     item.get("rationale", ""), _json(item.get("evidence", []))))
            if overall_score is None:
                self.connection.execute("UPDATE papers SET relevance_score=NULL,relevance_model='',updated_at=? WHERE paper_id=?",
                                        (_now(), row["paper_id"]))
            else:
                self.connection.execute("UPDATE papers SET relevance_score=?,relevance_model=?,updated_at=? WHERE paper_id=?",
                                        (overall_score,row["model"],_now(),row["paper_id"]))
                self.connection.execute("UPDATE relevance_assessments SET score=?,explanation=?,created_at=? WHERE paper_id=? AND model=? AND input_sha256=?",
                                        (overall_score,_json(assessment),_now(),row["paper_id"],row["model"],cache_key))

    def save_relevance_assessment(self, paper: dict[str, Any], query_hash: str, model: str,
                                  cache_key: str, assessment: dict[str, Any], overall_score: float | None,
                                  coverage: float) -> str:
        """기준별 설명·근거·복수 유형을 저장하고 알려진 점수만 기존 테이블에도 연결합니다."""
        paper_id = self._upsert_paper(paper)
        payload = _json(assessment)
        with self.connection:
            self.connection.execute("""INSERT INTO relevance_assessment_runs
                (paper_id,query_hash,model,cache_key,status,overall_score,coverage,assessment_json,created_at)
                VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET
                status=excluded.status,overall_score=excluded.overall_score,coverage=excluded.coverage,
                assessment_json=excluded.assessment_json,created_at=excluded.created_at""",
                (paper_id, query_hash, model, cache_key, assessment.get("status", "completed"), overall_score, coverage, payload, _now()))
            run = self.connection.execute("SELECT run_id FROM relevance_assessment_runs WHERE cache_key=?", (cache_key,)).fetchone()
            run_id = int(run[0])
            for item in assessment.get("criteria", []):
                self.connection.execute("""INSERT INTO relevance_assessment_items(run_id,criterion,score,status,rationale,evidence_json)
                    VALUES (?,?,?,?,?,?) ON CONFLICT(run_id,criterion) DO UPDATE SET score=excluded.score,status=excluded.status,rationale=excluded.rationale,evidence_json=excluded.evidence_json""",
                    (run_id,item["criterion"],item.get("score"),item.get("status","unknown"),item.get("rationale", ""),_json(item.get("evidence",[]))))
            for item in assessment.get("paper_types", []):
                self.connection.execute("""INSERT INTO paper_type_classifications(run_id,paper_type,confidence,rationale,evidence_json)
                    VALUES (?,?,?,?,?) ON CONFLICT(run_id,paper_type) DO UPDATE SET confidence=excluded.confidence,rationale=excluded.rationale,evidence_json=excluded.evidence_json""",
                    (run_id,item["type"],item.get("confidence"),item.get("rationale", ""),_json(item.get("evidence",[]))))
            if overall_score is not None:
                self.connection.execute("""INSERT INTO relevance_assessments(paper_id,model,input_sha256,score,explanation,created_at)
                    VALUES (?,?,?,?,?,?) ON CONFLICT(paper_id,model,input_sha256) DO UPDATE SET score=excluded.score,explanation=excluded.explanation,created_at=excluded.created_at""",
                    (paper_id,model,cache_key,overall_score,payload,_now()))
                self.connection.execute("UPDATE papers SET relevance_score=?, relevance_model=?, updated_at=? WHERE paper_id=?", (overall_score,model,_now(),paper_id))
        return paper_id

    def count_papers(self, favorite: bool | None = None, read: bool | None = None,
                     source: str | None = None, paper_type: str | None = None,
                     min_relevance: float | None = None, title_query: str | None = None) -> int:
        """즐겨찾기·읽음 필터를 적용한 전체 논문 수를 반환합니다."""
        clauses, params = [], []
        if favorite is not None:
            clauses.append("is_favorite=?")
            params.append(int(favorite))
        if read is not None:
            clauses.append("is_read=?")
            params.append(int(read))
        if source:
            clauses.append("EXISTS (SELECT 1 FROM paper_sources ps WHERE ps.paper_id=papers.paper_id AND ps.source=?)")
            params.append(source.casefold())
        if paper_type:
            clauses.append("EXISTS (SELECT 1 FROM paper_type_classifications pt JOIN relevance_assessment_runs rr USING(run_id) WHERE rr.paper_id=papers.paper_id AND pt.paper_type=? AND rr.status IN ('completed','partial'))")
            params.append(paper_type)
        if min_relevance is not None:
            clauses.append("relevance_score >= ?")
            params.append(float(min_relevance))
        if title_query and title_query.strip():
            clauses.append("(title LIKE ? ESCAPE '\\' OR abstract LIKE ? ESCAPE '\\')")
            escaped = title_query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            params.extend((f"%{escaped}%", f"%{escaped}%"))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        row = self.connection.execute(f"SELECT COUNT(*) FROM papers{where}", params).fetchone()
        return int(row[0])

    def search_history(self, limit: int = 50) -> list[dict[str, Any]]:
        """최근 검색 조건과 실행 결과 요약을 조회합니다."""

        rows = self.connection.execute(
            "SELECT * FROM search_runs ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["query"] = json.loads(item.pop("query_json"))
            result.append(item)
        return result

    def search_results(self, search_run_id: str) -> list[dict[str, Any]]:
        """특정 검색 실행에서 찾은 논문을 결과 순서대로 반환합니다."""

        rows = self.connection.execute(
            """SELECT p.*, r.result_rank, r.matched_keywords_json
               FROM search_results r JOIN papers p USING(paper_id)
               WHERE r.search_run_id=? ORDER BY r.result_rank""",
            (search_run_id,),
        ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["matched_keywords"] = json.loads(item.pop("matched_keywords_json"))
            item["metadata"] = json.loads(item.pop("metadata_json"))
            results.append(item)
        return results

    def relevance_history(self, paper_id: str) -> list[dict[str, Any]]:
        """논문별 관련성 점수와 평가 모델 이력을 반환합니다."""

        rows = self.connection.execute(
            """SELECT model, input_sha256, score, explanation, created_at
               FROM relevance_assessments WHERE paper_id=? ORDER BY created_at DESC, assessment_id DESC""",
            (paper_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def analysis_results(self, paper_id: str) -> list[dict[str, Any]]:
        """요약 저장 테이블이 초기화된 경우 해당 논문의 분석 결과를 반환합니다."""

        table = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_analyses'"
        ).fetchone()
        if not table:
            return []
        rows = self.connection.execute(
            """SELECT cache_key, model, analysis_role, prompt_version, analysis_scope,
                      analysis_strategy, chunk_count, status, analysis_json, paper_json, updated_at, review_status
               FROM paper_analyses WHERE paper_id=? ORDER BY updated_at DESC""",
            (paper_id,),
        ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["analysis"] = json.loads(item.pop("analysis_json")) if item["analysis_json"] else None
            paper_metadata = json.loads(item.pop("paper_json") or "{}")
            item["analysis_mode"] = paper_metadata.get("_analysis_mode") or "legacy"
            item["omitted_sections"] = paper_metadata.get("_omitted_sections") or []
            results.append(item)
        return results

    def analysis_results_many(self, paper_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
        """여러 논문의 분석 이력을 한 번의 조회로 가져와 대시보드 N+1 쿼리를 막습니다."""
        ids = list(dict.fromkeys(paper_ids))
        results: dict[str, list[dict[str, Any]]] = {paper_id: [] for paper_id in ids}
        if not ids:
            return results
        table = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_analyses'"
        ).fetchone()
        if not table:
            return results
        for start in range(0, len(ids), 900):
            group = ids[start:start + 900]
            placeholders = ",".join("?" for _ in group)
            rows = self.connection.execute(
                f"""SELECT paper_id, cache_key, model, analysis_role, prompt_version, analysis_scope,
                           analysis_strategy, chunk_count, status, analysis_json, paper_json, updated_at, review_status
                    FROM paper_analyses WHERE paper_id IN ({placeholders})
                    ORDER BY updated_at DESC""", group
            ).fetchall()
            for row in rows:
                item = dict(row)
                paper_id = item["paper_id"]
                item["analysis"] = json.loads(item.pop("analysis_json")) if item["analysis_json"] else None
                paper_metadata = json.loads(item.pop("paper_json") or "{}")
                item["analysis_mode"] = paper_metadata.get("_analysis_mode") or "legacy"
                item["omitted_sections"] = paper_metadata.get("_omitted_sections") or []
                results[paper_id].append(item)
        return results

    def get_search(self, search_run_id: str) -> dict[str, Any] | None:
        """검색 및 내보내기 상태를 한 실행 단위로 조회합니다."""
        row = self.connection.execute("SELECT * FROM search_runs WHERE search_run_id=?", (search_run_id,)).fetchone()
        if not row:
            return None
        result = dict(row)
        result["query"] = json.loads(result.pop("query_json"))
        return result

    def close(self) -> None:
        """SQLite 연결을 닫습니다."""

        self.connection.close()

    def __enter__(self) -> "ResearchDatabase":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()
