"""페이지 좌표를 보존하는 PDF 텍스트 파서."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Protocol


class PDFParseError(RuntimeError):
    """PDF를 읽거나 페이지 텍스트를 추출하지 못했습니다."""


class PDFParser(Protocol):
    """서로 다른 PDF 파서 구현이 따를 인터페이스."""

    def parse(self, path: str) -> dict[str, Any]: ...


SECTION_PATTERNS = (
    ("abstract", r"^(abstract|초록)\b"),
    ("introduction", r"^(\d+\.?\s*)?(introduction|background|서론|연구 배경)\b"),
    ("methods", r"^(\d+\.?\s*)?(methods?|materials and methods|statistical methods?|statistical analysis|methodology|방법|연구 방법|통계 분석)\b"),
    ("theory", r"^(\d+\.?\s*)?(theory|theoretical properties|asymptotic|이론|이론적 성질)\b"),
    ("simulation", r"^(\d+\.?\s*)?(simulation|simulations|시뮬레이션)\b"),
    ("results", r"^(\d+\.?\s*)?(results?|실험 결과|결과)\b"),
    ("data_analysis", r"^(\d+\.?\s*)?(data analysis|application|case study|real data|자료 분석|실제 자료)\b"),
    ("discussion", r"^(\d+\.?\s*)?(discussion|고찰)\b"),
    ("conclusion", r"^(\d+\.?\s*)?(conclusions?|summary|결론|요약)\b"),
    ("references", r"^(references|bibliography|참고문헌)\b"),
)


@dataclass
class PyMuPDFParser:
    """페이지 텍스트·블록 좌표를 유지하고 반복 머리말을 표시합니다."""

    max_pages: int = 500
    remove_repeated_margins: bool = True

    def parse(self, path: str) -> dict[str, Any]:
        try:
            import pymupdf
            document = pymupdf.open(path)
        except Exception as exc:
            raise PDFParseError(f"PyMuPDF가 PDF를 열지 못했습니다: {exc}") from exc
        try:
            if document.is_encrypted:
                raise PDFParseError("암호화된 PDF는 파싱할 수 없습니다.")
            if len(document) > self.max_pages:
                raise PDFParseError(f"페이지 수가 제한({self.max_pages})을 초과했습니다.")
            raw_pages: list[dict[str, Any]] = []
            margin_counter: Counter[str] = Counter()
            for index, page in enumerate(document):
                blocks = []
                for block in page.get_text("dict", sort=True).get("blocks", []):
                    bbox = [round(float(x), 2) for x in block.get("bbox", (0, 0, 0, 0))]
                    if block.get("type") != 0:
                        blocks.append({"type": "image", "bbox": bbox, "text": "", "candidate": "figure"})
                        continue
                    lines = ["".join(span.get("text", "") for span in line.get("spans", [])) for line in block.get("lines", [])]
                    text = "\n".join(lines).strip()
                    if not text:
                        continue
                    blocks.append({"type": "text", "bbox": bbox, "text": text, "candidate": _block_kind(text)})
                    if bbox[1] < page.rect.height * 0.10 or bbox[3] > page.rect.height * 0.90:
                        margin_counter[_normalize_margin(text)] += 1
                raw_pages.append({"page_number": index + 1, "width": page.rect.width, "height": page.rect.height, "blocks": blocks})
            repeated = {text for text, count in margin_counter.items() if count >= max(2, len(raw_pages) * 0.35)}
            pages: list[dict[str, Any]] = []
            section_rows: list[dict[str, Any]] = []
            current_section = "body"
            warnings: list[str] = []
            for page in raw_pages:
                kept: list[dict[str, Any]] = []
                page_texts: list[str] = []
                for block in page["blocks"]:
                    text = block["text"]
                    if self.remove_repeated_margins and block["type"] == "text" and (
                        _normalize_margin(text) in repeated or re.fullmatch(r"\s*\d{1,4}\s*", text)
                    ):
                        block["removed_margin"] = True
                        continue
                    if block["type"] == "text":
                        heading = _section_heading(text)
                        if heading:
                            current_section = heading
                        block["section"] = current_section
                        if _looks_like_math_loss(text):
                            block["math_extraction_warning"] = True
                        page_texts.append(text)
                        section_rows.append({"name": current_section, "text": text, "page_start": page["page_number"], "page_end": page["page_number"]})
                    kept.append(block)
                text = "\n".join(page_texts)
                if not text.strip():
                    warnings.append(f"p. {page['page_number']}: 텍스트를 추출하지 못했습니다. 스캔 이미지일 수 있습니다.")
                if any(block.get("math_extraction_warning") for block in kept):
                    warnings.append(f"p. {page['page_number']}: 수식 문자가 손실되었을 가능성이 있어 원본 PDF 확인이 필요합니다.")
                pages.append({"page_number": page["page_number"], "text": text, "blocks": kept})
            combined = _merge_sections(section_rows)
            if not any(section["name"] == "references" for section in combined):
                warnings.append("참고문헌 구간을 자동 식별하지 못했습니다.")
            warnings.append("수식·표·그림 식별은 텍스트 및 배치 휴리스틱이며 정확한 구조 복원을 보장하지 않습니다.")
            return {"parser": "pymupdf", "parser_version": getattr(pymupdf, "__version__", "unknown"),
                    "page_count": len(pages), "pages": pages, "sections": combined, "warnings": warnings,
                    "equation_extraction": "heuristic_text_only", "full_text": "\n\f\n".join(p["text"] for p in pages)}
        finally:
            document.close()


def page_sections(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """PDF 분석용 구간을 페이지·섹션별로 구성해 인용 위치 범위를 좁힙니다."""
    result: list[dict[str, Any]] = []
    for page in parsed.get("pages", []):
        page_number = page.get("page_number")
        grouped: dict[str, list[str]] = {}
        for block in page.get("blocks", []):
            text = block.get("text", "").strip()
            name = block.get("section") or "본문"
            if (block.get("type") == "text" and text and not block.get("removed_margin")
                    and name != "references"):
                grouped.setdefault(name, []).append(text)
        for name, texts in grouped.items():
            result.append({"name": name, "text": "\n".join(texts),
                           "page_start": page_number, "page_end": page_number})
    return result


def _normalize_margin(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _block_kind(text: str) -> str:
    if re.search(r"\b(table|표)\s*\d+", text, re.I):
        return "table_candidate"
    if re.search(r"\b(figure|fig\.?|그림)\s*\d+", text, re.I):
        return "figure_caption"
    if re.search(r"[=∑∫√≤≥∏∞]|\\(?:frac|sum|beta|alpha|theta)", text):
        return "equation_candidate"
    return "paragraph"


def _section_heading(text: str) -> str | None:
    candidate = re.sub(r"\s+", " ", text.strip().splitlines()[0])[:100]
    if len(candidate) > 90 or candidate.count(" ") > 12:
        return None
    for name, pattern in SECTION_PATTERNS:
        if re.match(pattern, candidate, re.I):
            return name
    return None


def _looks_like_math_loss(text: str) -> bool:
    return "\ufffd" in text or bool(re.search(r"[\ue000-\uf8ff]", text))


def _merge_sections(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    for row in rows:
        if sections and sections[-1]["name"] == row["name"]:
            sections[-1]["text"] += "\n" + row["text"]
            sections[-1]["page_end"] = row["page_end"]
        else:
            sections.append(dict(row))
    return sections


class DoclingParser:
    """선택형 Docling 백엔드 자리표시자; 의존성이 없으면 사용법을 안내합니다."""

    def parse(self, path: str) -> dict[str, Any]:
        try:
            from docling.document_converter import DocumentConverter
        except ImportError as exc:
            raise PDFParseError("Docling은 선택 의존성으로 설치되지 않았습니다. 기본 PyMuPDF 파서를 사용하세요.") from exc
        result = DocumentConverter().convert(path).document
        text = result.export_to_markdown()
        return {"parser": "docling", "page_count": None, "pages": [], "sections": [{"name": "body", "text": text, "page_start": None, "page_end": None}], "warnings": ["Docling 출력은 페이지별 좌표 정보가 제한될 수 있습니다."], "equation_extraction": "not_guaranteed", "full_text": text}
