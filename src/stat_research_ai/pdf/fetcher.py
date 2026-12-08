"""공개 PDF 다운로드 및 업로드 검증."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from stat_research_ai.pdf.security import UnsafePDFSource, redirect_url, validate_pdf_bytes


@dataclass(frozen=True)
class PDFAsset:
    sha256: str
    path: Path
    size_bytes: int
    source_url: str
    source: str


class PDFDownloader:
    """리다이렉션별 SSRF 검사와 크기·시간 제한을 적용해 공개 PDF를 받습니다."""

    def __init__(self, storage_path: str | Path, max_size_mb: int = 50,
                 timeout_seconds: float = 30, max_redirects: int = 5,
                 session: requests.Session | None = None) -> None:
        self.storage_path = Path(storage_path)
        self.max_bytes = max_size_mb * 1024 * 1024
        self.timeout = (min(10.0, timeout_seconds), timeout_seconds)
        self.max_redirects = max_redirects
        self.session = session or requests.Session()
        self.session.trust_env = False

    def download(self, url: str, source: str = "public") -> PDFAsset:
        current = url
        started = time.monotonic()
        for hop in range(self.max_redirects + 1):
            current = redirect_url(current, current)
            with self.session.get(current, stream=True, allow_redirects=False, timeout=self.timeout) as response:
                if response.is_redirect:
                    if hop >= self.max_redirects:
                        raise UnsafePDFSource("PDF 리다이렉션 한도를 초과했습니다.")
                    location = response.headers.get("Location")
                    if not location:
                        raise UnsafePDFSource("리다이렉션 주소가 없습니다.")
                    current = redirect_url(current, location)
                    continue
                response.raise_for_status()
                announced = response.headers.get("Content-Length")
                if announced and int(announced) > self.max_bytes:
                    raise UnsafePDFSource("PDF가 설정된 최대 크기를 초과합니다.")
                chunks: list[bytes] = []
                size = 0
                for chunk in response.iter_content(64 * 1024):
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise UnsafePDFSource("PDF가 설정된 최대 크기를 초과합니다.")
                    if time.monotonic() - started > self.timeout[1]:
                        raise UnsafePDFSource("PDF 다운로드 전체 제한 시간을 초과했습니다.")
                    chunks.append(chunk)
                data = b"".join(chunks)
                validate_pdf_bytes(data, response.headers.get("Content-Type"))
                return self._save(data, source, current)
        raise UnsafePDFSource("PDF를 받지 못했습니다.")

    def save_upload(self, data: bytes, filename: str, content_type: str | None = None) -> PDFAsset:
        """사용자가 선택한 PDF를 크기·유형 검증 후 저장합니다."""
        if len(data) > self.max_bytes:
            raise UnsafePDFSource("업로드 PDF가 설정된 최대 크기를 초과합니다.")
        if not filename.lower().endswith(".pdf"):
            raise UnsafePDFSource("업로드 파일 이름이 .pdf로 끝나야 합니다.")
        validate_pdf_bytes(data, content_type)
        return self._save(data, "user_upload", filename)

    def _save(self, data: bytes, source: str, source_url: str) -> PDFAsset:
        digest = hashlib.sha256(data).hexdigest()
        self.storage_path.mkdir(parents=True, exist_ok=True)
        path = self.storage_path / f"{digest}.pdf"
        if not path.exists():
            path.write_bytes(data)
        return PDFAsset(digest, path, len(data), source_url, source)


def public_pdf_candidate(paper: dict[str, Any]) -> tuple[str, str] | None:
    """명시적으로 공개된 arXiv 또는 OpenAlex OA PDF만 후보로 반환합니다."""
    metadata = paper.get("metadata") if isinstance(paper.get("metadata"), dict) else {}
    merged = {**metadata, **paper}
    arxiv_id = str(merged.get("arxiv_id") or "").strip()
    if arxiv_id:
        import re
        if re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})", arxiv_id, re.I):
            return f"https://arxiv.org/pdf/{arxiv_id}", "arxiv"
    oa = merged.get("open_access")
    location = merged.get("best_oa_location")
    if isinstance(oa, dict) and oa.get("is_oa") is True and isinstance(location, dict):
        url = location.get("pdf_url")
        if url:
            return str(url), "openalex_oa"
    oa_flag = merged.get("is_oa", merged.get("is_open_access"))
    if merged.get("source") == "openalex" and oa_flag in (True, "true", "True", 1):
        url = (location.get("pdf_url") if isinstance(location, dict) else None) or merged.get("pdf_url")
        if url:
            return str(url), "openalex_oa"
    return None
