"""대시보드에서 요청한 경우에만 수행하는 연결·자원 상태 점검."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psutil
import requests


def _probe(url: str, *, local_only: bool = False, timeout: float = 4.0) -> dict[str, Any]:
    parsed = urlsplit(url)
    local_host = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if (local_only and not (parsed.scheme == "http" and local_host)) or (not local_only and parsed.scheme != "https"):
        return {"status": "blocked", "detail": "허용되지 않은 연결 주소입니다.",
                "solution": "Ollama는 config.yaml의 localhost 주소를 사용하고, 학술 API는 HTTPS 설정을 확인하세요."}
    start = time.monotonic()
    try:
        response = requests.get(url, timeout=timeout, headers={"User-Agent": "StatResearchAI/0.1"}, allow_redirects=False)
        if response.status_code < 200 or response.status_code >= 300:
            raise requests.HTTPError(f"HTTP {response.status_code}; redirect는 따라가지 않습니다.")
        return {"status": "ok", "detail": f"HTTP {response.status_code}", "elapsed_seconds": round(time.monotonic() - start, 3)}
    except requests.RequestException as exc:
        return {"status": "error", "detail": f"{type(exc).__name__}: {exc}",
                "solution": "네트워크 연결, API 서비스 상태, 방화벽을 확인한 뒤 다시 점검하세요.",
                "elapsed_seconds": round(time.monotonic() - start, 3)}


def inspect_system(database_path: str | Path, ollama_base_url: str) -> dict[str, Any]:
    """SQLite, Ollama, 세 학술 API, 디스크 및 현재 메모리 사용량을 확인합니다."""
    db_path = Path(database_path)
    result: dict[str, Any] = {"checked_at": time.strftime("%Y-%m-%d %H:%M:%S %Z")}
    try:
        with sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True, timeout=3) as connection:
            check = connection.execute("PRAGMA quick_check").fetchone()[0]
            result["sqlite"] = {"status": "ok" if check == "ok" else "error", "detail": str(check), "path": str(db_path)}
    except sqlite3.Error as exc:
        result["sqlite"] = {"status": "error", "detail": f"{type(exc).__name__}: {exc}",
                            "solution": "DB 경로와 파일 권한을 확인하고 다른 프로세스의 잠금이 끝난 뒤 다시 점검하세요.", "path": str(db_path)}

    base = ollama_base_url.rstrip("/")
    result["ollama"] = _probe(f"{base}/api/tags", local_only=True)
    for label, url in {
        "OpenAlex": "https://api.openalex.org/works?search=statistics&per-page=1",
        "PubMed": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/einfo.fcgi?db=pubmed&retmode=json",
        "arXiv": "https://export.arxiv.org/api/query?search_query=all:statistics&max_results=1",
    }.items():
        result[label] = _probe(url)

    usage = psutil.virtual_memory()
    result["memory"] = {"status": "ok", "total_gb": round(usage.total / 1024**3, 2),
                         "available_gb": round(usage.available / 1024**3, 2),
                         "used_percent": usage.percent}
    try:
        disk = psutil.disk_usage(str(db_path.parent.resolve()))
        result["disk"] = {"status": "ok", "free_gb": round(disk.free / 1024**3, 2),
                          "used_percent": disk.percent, "path": str(db_path.parent)}
    except OSError as exc:
        result["disk"] = {"status": "error", "detail": str(exc), "solution": "DB가 위치한 드라이브의 연결과 읽기 권한을 확인하세요."}
    return result

