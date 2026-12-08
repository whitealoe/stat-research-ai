"""SQLite에 PDF 수집 상태와 파싱 결과를 보존합니다."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from stat_research_ai.storage.database import ResearchDatabase


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PDFRepository:
    """기존 ResearchDatabase에 PDF 테이블을 추가하는 비파괴 확장입니다."""

    def __init__(self, database: ResearchDatabase) -> None:
        self.db = database
        self.db.connection.executescript("""
            CREATE TABLE IF NOT EXISTS paper_documents (
                document_id TEXT PRIMARY KEY,
                paper_id TEXT NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
                sha256 TEXT,
                file_path TEXT,
                source TEXT NOT NULL,
                source_url TEXT NOT NULL DEFAULT '',
                original_filename TEXT NOT NULL DEFAULT '',
                mime_type TEXT NOT NULL DEFAULT 'application/pdf',
                size_bytes INTEGER,
                status TEXT NOT NULL CHECK(status IN ('downloaded','parsed','failed')),
                parser_name TEXT,
                parser_version TEXT,
                page_count INTEGER,
                parsed_json TEXT,
                warnings_json TEXT NOT NULL DEFAULT '[]',
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(paper_id,sha256)
            );
            CREATE INDEX IF NOT EXISTS idx_paper_documents_latest ON paper_documents(paper_id, updated_at DESC);
        """)
        self.db.connection.commit()

    def save(self, paper_id: str, asset: Any, parsed: dict[str, Any] | None = None,
             original_filename: str = "", error: str | None = None) -> str:
        status = "failed" if error else ("parsed" if parsed else "downloaded")
        now = _now()
        existing = self.db.connection.execute(
            "SELECT document_id FROM paper_documents WHERE paper_id=? AND sha256=?", (paper_id, asset.sha256)
        ).fetchone()
        document_id = existing["document_id"] if existing else str(uuid.uuid4())
        self.db.connection.execute("""INSERT INTO paper_documents
            (document_id,paper_id,sha256,file_path,source,source_url,original_filename,size_bytes,status,
             parser_name,parser_version,page_count,parsed_json,warnings_json,error,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(paper_id,sha256) DO UPDATE SET file_path=excluded.file_path,source=excluded.source,
             source_url=excluded.source_url,size_bytes=excluded.size_bytes,status=excluded.status,
             parser_name=excluded.parser_name,parser_version=excluded.parser_version,page_count=excluded.page_count,
             parsed_json=excluded.parsed_json,warnings_json=excluded.warnings_json,error=excluded.error,updated_at=excluded.updated_at""",
            (document_id,paper_id,asset.sha256,str(asset.path),asset.source,asset.source_url,original_filename,
             asset.size_bytes,status,(parsed or {}).get("parser"),(parsed or {}).get("parser_version"),
             (parsed or {}).get("page_count"),json.dumps(parsed,ensure_ascii=False) if parsed else None,
             json.dumps((parsed or {}).get("warnings",[]),ensure_ascii=False),error,now,now))
        self.db.connection.commit()
        return document_id

    def latest(self, paper_id: str) -> dict[str, Any] | None:
        row = self.db.connection.execute(
            "SELECT * FROM paper_documents WHERE paper_id=? ORDER BY updated_at DESC LIMIT 1", (paper_id,)
        ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["parsed"] = json.loads(result.pop("parsed_json")) if result.get("parsed_json") else None
        result["warnings"] = json.loads(result.pop("warnings_json") or "[]")
        return result

    def record_failure(self, paper_id: str, source: str, source_url: str, error: str) -> str:
        """다운로드 자체가 실패해도 논문별 실패 이력을 남깁니다."""
        document_id = str(uuid.uuid4())
        now = _now()
        self.db.connection.execute(
            """INSERT INTO paper_documents(document_id,paper_id,source,source_url,status,error,created_at,updated_at)
               VALUES(?,?,?,?,'failed',?,?,?)""",
            (document_id, paper_id, source, source_url, error, now, now),
        )
        self.db.connection.commit()
        return document_id

    def parsed(self, paper_id: str) -> dict[str, Any] | None:
        row = self.db.connection.execute(
            "SELECT parsed_json FROM paper_documents WHERE paper_id=? AND status='parsed' ORDER BY updated_at DESC LIMIT 1", (paper_id,)
        ).fetchone()
        return json.loads(row["parsed_json"]) if row and row["parsed_json"] else None
