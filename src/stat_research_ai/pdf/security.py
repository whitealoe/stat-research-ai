"""PDF 원문 요청에 사용하는 URL 및 파일 검증."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urljoin, urlsplit


class UnsafePDFSource(ValueError):
    """허용할 수 없는 외부 PDF 주소 또는 응답."""


def validate_public_url(url: str) -> str:
    """외부 공개 HTTP(S) 주소만 허용하고 내부망/localhost를 차단합니다."""
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise UnsafePDFSource("PDF 주소는 http 또는 https와 정상 호스트명이 필요합니다.")
    expected_port = 443 if parsed.scheme.lower() == "https" else 80
    if parsed.username or parsed.password or parsed.port not in (None, expected_port):
        raise UnsafePDFSource("인증 정보 또는 비표준 포트가 포함된 주소는 허용하지 않습니다.")
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise UnsafePDFSource("localhost 및 내부 도메인은 요청할 수 없습니다.")
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addresses = {ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))}
        except OSError as exc:
            raise UnsafePDFSource(f"호스트를 확인하지 못했습니다: {host}") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise UnsafePDFSource("사설·예약·로컬 IP 주소는 요청할 수 없습니다.")
    return parsed.geturl()


def validate_pdf_bytes(data: bytes, content_type: str | None = None) -> None:
    """파일 시그니처와 응답 유형을 검사합니다."""
    if not data.startswith(b"%PDF-"):
        raise UnsafePDFSource("다운로드 파일의 PDF 서명을 확인할 수 없습니다.")
    if content_type:
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type not in {"application/pdf", "application/octet-stream", "binary/octet-stream"}:
            raise UnsafePDFSource(f"PDF가 아닌 응답 유형입니다: {media_type}")


def redirect_url(current_url: str, location: str) -> str:
    """리다이렉션 대상도 별도로 검증할 수 있게 정규화합니다."""
    return validate_public_url(urljoin(current_url, location))
