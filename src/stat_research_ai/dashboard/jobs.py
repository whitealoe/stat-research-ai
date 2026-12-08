"""SQLite 영속 작업 큐와 단일 순차 worker."""

from __future__ import annotations

import hashlib
import fcntl
import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


class JobQueue:
    """작업, 논문별 항목, 통합 이벤트 로그를 SQLite에 보존합니다."""

    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA busy_timeout=30000")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self._schema()

    def _schema(self) -> None:
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS research_jobs (
                job_id TEXT PRIMARY KEY, job_type TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('pending','running','completed','failed','cancelled')),
                idempotency_key TEXT NOT NULL, payload_json TEXT NOT NULL,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                total_items INTEGER NOT NULL DEFAULT 0, completed_items INTEGER NOT NULL DEFAULT 0,
                failed_items INTEGER NOT NULL DEFAULT 0, cancelled_items INTEGER NOT NULL DEFAULT 0,
                error TEXT, created_at TEXT NOT NULL, started_at TEXT, updated_at TEXT NOT NULL,
                completed_at TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_active_idempotency
                ON research_jobs(idempotency_key) WHERE status IN ('pending','running');
            CREATE INDEX IF NOT EXISTS idx_jobs_recent ON research_jobs(created_at DESC);
            CREATE TABLE IF NOT EXISTS research_job_items (
                item_id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES research_jobs(job_id) ON DELETE CASCADE,
                item_key TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('pending','running','completed','failed','cancelled')),
                payload_json TEXT NOT NULL, result_json TEXT, error TEXT, elapsed_seconds REAL,
                created_at TEXT NOT NULL, started_at TEXT, completed_at TEXT, UNIQUE(job_id,item_key)
            );
            CREATE INDEX IF NOT EXISTS idx_job_items_status ON research_job_items(job_id,status);
            CREATE TABLE IF NOT EXISTS research_job_logs (
                log_id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, item_id TEXT,
                level TEXT NOT NULL, event TEXT NOT NULL, message TEXT NOT NULL,
                details_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_job_logs_recent ON research_job_logs(created_at DESC);
        """)

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "JobQueue":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def log(self, level: str, event: str, message: str, *, job_id: str | None = None,
            item_id: str | None = None, details: dict[str, Any] | None = None) -> None:
        self.db.execute("INSERT INTO research_job_logs(job_id,item_id,level,event,message,details_json,created_at) VALUES(?,?,?,?,?,?,?)",
                        (job_id, item_id, level, event, message, _json(details or {}), _now()))

    def recover_interrupted(self) -> int:
        """프로세스 종료 때 running이던 항목만 pending으로 되돌립니다."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            rows = self.db.execute("SELECT job_id FROM research_jobs WHERE status='running'").fetchall()
            for row in rows:
                job_id = row["job_id"]
                self.db.execute("UPDATE research_job_items SET status='pending',started_at=NULL WHERE job_id=? AND status='running'", (job_id,))
                self.db.execute("UPDATE research_jobs SET status='pending',updated_at=? WHERE job_id=?", (_now(), job_id))
                self.log("warning", "recovered", "프로세스 종료 후 미완료 항목을 다시 대기열에 넣었습니다.", job_id=job_id)
            self.db.commit()
            return len(rows)
        except Exception:
            self.db.rollback()
            raise

    def enqueue(self, job_type: str, payload: dict[str, Any], items: list[dict[str, Any]],
                *, idempotency_key: str | None = None) -> tuple[str, bool]:
        if not items:
            raise ValueError("작업에는 처리할 항목이 필요합니다.")
        key = idempotency_key or hashlib.sha256(_json([job_type, payload, items]).encode()).hexdigest()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            existing = self.db.execute("SELECT job_id FROM research_jobs WHERE idempotency_key=? AND status IN ('pending','running')", (key,)).fetchone()
            if existing:
                self.db.commit()
                return str(existing["job_id"]), False
            job_id, now = str(uuid.uuid4()), _now()
            self.db.execute("INSERT INTO research_jobs(job_id,job_type,status,idempotency_key,payload_json,total_items,created_at,updated_at) VALUES(?,?,'pending',?,?,?, ?,?)",
                            (job_id, job_type, key, _json(payload), len(items), now, now))
            for index, item in enumerate(items):
                item_key = str(item.get("item_key") or item.get("paper_id") or index)
                self.db.execute("INSERT INTO research_job_items(item_id,job_id,item_key,status,payload_json,created_at) VALUES(?,?,?,'pending',?,?)",
                                (str(uuid.uuid4()), job_id, item_key, _json(item), now))
            self.log("info", "enqueued", f"{job_type} 작업을 대기열에 추가했습니다.", job_id=job_id,
                     details={"items": len(items)})
            self.db.commit()
            return job_id, True
        except Exception:
            self.db.rollback()
            raise

    def request_cancel(self, job_id: str) -> str:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT status FROM research_jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["status"] == "pending":
                now = _now()
                self.db.execute("UPDATE research_job_items SET status='cancelled',completed_at=? WHERE job_id=? AND status='pending'", (now, job_id))
                self.db.execute("UPDATE research_jobs SET status='cancelled',cancel_requested=1,cancelled_items=total_items,completed_at=?,updated_at=? WHERE job_id=?", (now, now, job_id))
                state = "cancelled"
            elif row["status"] == "running":
                self.db.execute("UPDATE research_jobs SET cancel_requested=1,updated_at=? WHERE job_id=?", (_now(), job_id))
                state = "cancel_requested"
            else:
                state = str(row["status"])
            self.log("warning", "cancel_requested", f"취소 상태: {state}", job_id=job_id)
            self.db.commit()
            return state
        except Exception:
            self.db.rollback()
            raise

    def cancellation_requested(self, job_id: str) -> bool:
        row = self.db.execute("SELECT cancel_requested FROM research_jobs WHERE job_id=?", (job_id,)).fetchone()
        return bool(row and row[0])

    def claim_next(self) -> dict[str, Any] | None:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if self.db.execute("SELECT 1 FROM research_job_items WHERE status='running' LIMIT 1").fetchone():
                self.db.commit()
                return None
            job = self.db.execute("SELECT * FROM research_jobs j WHERE j.status IN ('pending','running') AND EXISTS (SELECT 1 FROM research_job_items i WHERE i.job_id=j.job_id AND i.status='pending') ORDER BY j.created_at LIMIT 1").fetchone()
            if job is None:
                self.db.commit()
                return None
            job_id = job["job_id"]
            if job["cancel_requested"]:
                now = _now()
                self.db.execute("UPDATE research_job_items SET status='cancelled',completed_at=? WHERE job_id=? AND status='pending'", (now, job_id))
                self._refresh_job(job_id)
                self.db.commit()
                return None
            item = self.db.execute("SELECT * FROM research_job_items WHERE job_id=? AND status='pending' ORDER BY rowid LIMIT 1", (job_id,)).fetchone()
            if item is None:
                self._refresh_job(job_id)
                self.db.commit()
                return None
            now = _now()
            self.db.execute("UPDATE research_jobs SET status='running',started_at=COALESCE(started_at,?),updated_at=? WHERE job_id=?", (now, now, job_id))
            self.db.execute("UPDATE research_job_items SET status='running',started_at=? WHERE item_id=?", (now, item["item_id"]))
            self.db.commit()
            return {"job_id": job_id, "job_type": job["job_type"], "payload": json.loads(job["payload_json"]),
                    "item_id": item["item_id"], "item": json.loads(item["payload_json"])}
        except Exception:
            self.db.rollback()
            raise

    def complete_item(self, job_id: str, item_id: str, *, result: Any = None,
                      elapsed_seconds: float = 0.0) -> None:
        self._finish_item(job_id, item_id, "completed", result=result, elapsed_seconds=elapsed_seconds)

    def fail_item(self, job_id: str, item_id: str, error: str, *, elapsed_seconds: float = 0.0) -> None:
        self._finish_item(job_id, item_id, "failed", error=error, elapsed_seconds=elapsed_seconds)

    def cancel_item(self, job_id: str, item_id: str, *, elapsed_seconds: float = 0.0) -> None:
        """실행 중 항목을 분석의 안전한 중단 지점에서 취소 완료로 기록합니다."""
        self._finish_item(job_id, item_id, "cancelled", error="사용자가 안전 경계에서 취소했습니다.",
                          elapsed_seconds=elapsed_seconds)

    def _finish_item(self, job_id: str, item_id: str, status: str, *, result: Any = None,
                     error: str | None = None, elapsed_seconds: float = 0.0) -> None:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            now = _now()
            self.db.execute("UPDATE research_job_items SET status=?,result_json=?,error=?,elapsed_seconds=?,completed_at=? WHERE item_id=? AND job_id=? AND status='running'",
                            (status, _json(result) if result is not None else None, error, max(0, elapsed_seconds), now, item_id, job_id))
            self._refresh_job(job_id)
            self.log("error" if status == "failed" else "info", status, error or f"항목 {status}", job_id=job_id, item_id=item_id)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def _refresh_job(self, job_id: str) -> None:
        counts = {row["status"]: row["n"] for row in self.db.execute("SELECT status,COUNT(*) n FROM research_job_items WHERE job_id=? GROUP BY status", (job_id,))}
        all_count = sum(counts.values())
        pending = counts.get("pending", 0) + counts.get("running", 0)
        row = self.db.execute("SELECT cancel_requested,status FROM research_jobs WHERE job_id=?", (job_id,)).fetchone()
        final = None
        if pending == 0:
            if counts.get("failed", 0):
                final = "failed"
            elif counts.get("cancelled", 0) or (row["cancel_requested"] and counts.get("completed", 0) < all_count):
                final = "cancelled"
            else:
                final = "completed"
        now = _now()
        self.db.execute("UPDATE research_jobs SET completed_items=?,failed_items=?,cancelled_items=?,status=COALESCE(?,status),completed_at=CASE WHEN ? IS NOT NULL THEN ? ELSE completed_at END,updated_at=? WHERE job_id=?",
                        (counts.get("completed", 0), counts.get("failed", 0), counts.get("cancelled", 0), final, final, now, now, job_id))
        if row["cancel_requested"] and pending:
            self.db.execute("UPDATE research_job_items SET status='cancelled',completed_at=? WHERE job_id=? AND status='pending'", (now, job_id))
            self._refresh_job(job_id)

    def retry_failed(self, job_id: str) -> tuple[str, bool]:
        job = self.db.execute("SELECT job_type,payload_json FROM research_jobs WHERE job_id=?", (job_id,)).fetchone()
        if job is None:
            raise KeyError(job_id)
        items = self.db.execute("SELECT item_key,payload_json FROM research_job_items WHERE job_id=? AND status='failed' ORDER BY item_key", (job_id,)).fetchall()
        if not items:
            raise ValueError("재시도할 실패 항목이 없습니다.")
        payloads = [dict(json.loads(row["payload_json"]), item_key=row["item_key"]) for row in items]
        retry_key = f"retry:{job_id}:{hashlib.sha256(_json(payloads).encode()).hexdigest()}"
        return self.enqueue(job["job_type"], json.loads(job["payload_json"]), payloads, idempotency_key=retry_key)

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM research_jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        job_ids = [row["job_id"] for row in rows]
        grouped: dict[str, list[sqlite3.Row]] = {job_id: [] for job_id in job_ids}
        if job_ids:
            marks = ",".join("?" for _ in job_ids)
            for item in self.db.execute(f"SELECT * FROM research_job_items WHERE job_id IN ({marks}) ORDER BY rowid", job_ids):
                grouped[item["job_id"]].append(item)
        output = []
        for row in rows:
            data = dict(row)
            data["payload"] = json.loads(data.pop("payload_json"))
            data["items"] = []
            elapsed = []
            for item in grouped[row["job_id"]]:
                entry = dict(item)
                entry["payload"] = json.loads(entry.pop("payload_json"))
                entry["result"] = json.loads(entry.pop("result_json")) if entry.get("result_json") else None
                if entry.get("elapsed_seconds") is not None:
                    elapsed.append(entry["elapsed_seconds"])
                data["items"].append(entry)
            data["eta_seconds"] = (sum(elapsed) / len(elapsed) * (data["total_items"] - data["completed_items"] - data["failed_items"] - data["cancelled_items"])) if elapsed else None
            output.append(data)
        return output

    def logs(self, limit: int = 200) -> list[dict[str, Any]]:
        return [dict(row) for row in self.db.execute("SELECT * FROM research_job_logs ORDER BY log_id DESC LIMIT ?", (limit,)).fetchall()]

    def retryable_items(self, job_id: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self.db.execute("SELECT * FROM research_job_items WHERE job_id=? AND status='failed'", (job_id,))]


_workers_lock = threading.Lock()
_workers: dict[str, threading.Thread] = {}
_worker_lock_files: dict[str, Any] = {}


class JobCancelled(RuntimeError):
    """작업 취소 요청을 분석 안전 경계에서 전달합니다."""


def start_worker(database_path: str | Path, handler: Callable[[dict[str, Any]], Any], poll_seconds: float = 0.5) -> None:
    """프로세스당 DB 경로별 worker를 하나만 실행합니다 (Streamlit rerun 중복 방지)."""
    path = str(Path(database_path).resolve())
    with _workers_lock:
        existing = _workers.get(path)
        if existing and existing.is_alive():
            return
        lock_file = open(path + ".worker.lock", "a", encoding="utf-8")
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock_file.close()
            return
        try:
            recovery_queue = JobQueue(path)
            try:
                recovery_queue.recover_interrupted()
            finally:
                recovery_queue.close()
        except Exception:
            lock_file.close()
            raise

        def run() -> None:
            queue = None
            try:
                queue = JobQueue(path)
                while True:
                    try:
                        claimed = queue.claim_next()
                        if claimed is None:
                            time.sleep(poll_seconds)
                            continue
                        started = time.monotonic()
                        try:
                            if queue.cancellation_requested(claimed["job_id"]):
                                queue.db.execute("UPDATE research_job_items SET status='cancelled',completed_at=? WHERE item_id=?", (_now(), claimed["item_id"]))
                                queue._refresh_job(claimed["job_id"])
                                continue
                            result = handler(claimed)
                            queue.complete_item(claimed["job_id"], claimed["item_id"], result=result,
                                                elapsed_seconds=time.monotonic() - started)
                        except JobCancelled:
                            queue.cancel_item(claimed["job_id"], claimed["item_id"],
                                              elapsed_seconds=time.monotonic() - started)
                        except Exception as exc:  # noqa: BLE001
                            queue.fail_item(claimed["job_id"], claimed["item_id"], f"{type(exc).__name__}: {exc}",
                                            elapsed_seconds=time.monotonic() - started)
                    except Exception as exc:  # keep worker alive after recoverable DB/handler errors
                        try:
                            queue.log("error", "worker_error", f"{type(exc).__name__}: {exc}")
                        except Exception:
                            pass
                        time.sleep(poll_seconds)
            finally:
                if queue is not None:
                    queue.close()
                with _workers_lock:
                    if _workers.get(path) is threading.current_thread():
                        _workers.pop(path, None)
                    owned_lock = _worker_lock_files.pop(path, None)
                if owned_lock is not None:
                    fcntl.flock(owned_lock.fileno(), fcntl.LOCK_UN)
                    owned_lock.close()

        thread = threading.Thread(target=run, name="statresearch-sqlite-worker", daemon=True)
        _workers[path] = thread
        _worker_lock_files[path] = lock_file
        thread.start()

