"""긴 논문을 섹션·페이지 경계를 고려해 추정 토큰 단위로 나눕니다."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SourceSection:
    """출처 문서의 섹션 텍스트와 위치 정보."""

    name: str
    text: str
    page_start: int | None = None
    page_end: int | None = None


@dataclass(frozen=True)
class DocumentChunk:
    """모델 한 번의 입력으로 보낼 텍스트 조각."""

    index: int
    section: str
    text: str
    page_start: int | None
    page_end: int | None
    estimated_tokens: int


def estimate_tokens(text: str) -> int:
    """한국어 문자와 영문 단어를 기준으로 보수적인 토큰 수를 추정합니다.

    모델마다 토크나이저가 다르므로 이 값은 사전 분할용 추정치입니다. 실제 입력·출력
    토큰 수는 Ollama 응답의 prompt_eval_count와 eval_count를 사용합니다.
    """

    if not text:
        return 0
    korean_chars = len(re.findall(r"[가-힣ㄱ-ㅎㅏ-ㅣ]", text))
    latin_words = re.findall(r"[A-Za-z0-9_]+(?:['’][A-Za-z]+)?", text)
    latin_tokens = sum(max(1, math.ceil(len(word) / 4)) for word in latin_words)
    other_chars = len(re.findall(r"[^\s가-힣ㄱ-ㅎㅏ-ㅣA-Za-z0-9_]", text))
    return max(1, korean_chars + latin_tokens + other_chars)


def _to_int(value: Any) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _decode_section_list(value: Any) -> list[dict[str, Any]]:
    """CSV JSON 열 또는 이미 디코딩된 섹션 목록을 통일합니다."""

    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


_HEADING_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*[.)]?\s*)?"
    r"(abstract|introduction|background|methods?|materials?\s+and\s+methods?|"
    r"statistical\s+analysis|results?|discussion|conclusions?|limitations?|"
    r"future\s+work|references|서론|배경|연구\s*방법|방법|통계\s*분석|결과|논의|결론|한계|후속\s*연구)"
    r"\s*[:.]?\s*$",
    re.IGNORECASE,
)


def _sections_from_full_text(text: str) -> list[SourceSection]:
    """페이지 구분자와 흔한 섹션 제목을 이용해 일반 텍스트를 분할합니다."""

    sections: list[SourceSection] = []
    pages = text.split("\f")
    active_name = "본문"
    active_text: list[str] = []
    active_start: int | None = None
    active_end: int | None = None

    def flush() -> None:
        nonlocal active_text, active_start, active_end
        content = "\n".join(active_text).strip()
        if content:
            sections.append(SourceSection(active_name, content, active_start, active_end))
        active_text = []
        active_start = None
        active_end = None

    for page_number, page_text in enumerate(pages, start=1):
        for line in page_text.splitlines():
            heading = _HEADING_RE.match(line)
            if heading:
                flush()
                active_name = heading.group(1).strip().title()
                continue
            if line.strip():
                if active_start is None:
                    active_start = page_number
                active_end = page_number
                active_text.append(line)
    flush()
    return sections


def get_source_sections(paper: dict[str, Any], prefer_full_text: bool = True) -> tuple[str, list[SourceSection]]:
    """논문 행에서 페이지·섹션 본문을 우선 선택하고, 없으면 초록을 사용합니다."""

    if prefer_full_text:
        for field in ("sections", "sections_json", "pages", "pages_json"):
            items = _decode_section_list(paper.get(field))
            if items:
                sections = []
                for item in items:
                    text = item.get("text") or item.get("content") or ""
                    if not isinstance(text, str) or not text.strip():
                        continue
                    section_name = str(item.get("section") or item.get("heading") or "본문")
                    page_start = _to_int(item.get("page_start") or item.get("page"))
                    page_end = _to_int(item.get("page_end") or item.get("page") or page_start)
                    sections.append(SourceSection(section_name, text.strip(), page_start, page_end))
                if sections:
                    return "full_text", sections

        full_text = paper.get("full_text")
        if isinstance(full_text, str) and full_text.strip():
            sections = _sections_from_full_text(full_text)
            if not sections:
                sections = [SourceSection("본문", full_text.strip())]
            return "full_text", sections

    abstract = paper.get("abstract")
    if isinstance(abstract, str) and abstract.strip():
        return "abstract", [SourceSection("Abstract", abstract.strip())]
    # PDF 업로드/파싱 결과에는 초록이 별도 열이 아닌 섹션 목록에만 있을 수 있습니다.
    for field in ("sections", "sections_json", "pages", "pages_json"):
        for item in _decode_section_list(paper.get(field)):
            name = str(item.get("section") or item.get("heading") or "").strip().casefold()
            text = item.get("text") or item.get("content") or ""
            if name in {"abstract", "summary", "초록", "요약"} and isinstance(text, str) and text.strip():
                return "abstract", [SourceSection(
                    "Abstract", text.strip(), _to_int(item.get("page_start") or item.get("page")),
                    _to_int(item.get("page_end") or item.get("page")),
                )]
    return "metadata_only", []


_UNIT_RE = re.compile(r"\s+|[가-힣ㄱ-ㅎㅏ-ㅣ]|[A-Za-z0-9_]+(?:['’][A-Za-z]+)?|[^\s]", re.UNICODE)


def _unit_cost(unit: str) -> int:
    if not unit or unit.isspace():
        return 0
    if re.fullmatch(r"[가-힣ㄱ-ㅎㅏ-ㅣ]", unit):
        return 1
    if re.fullmatch(r"[A-Za-z0-9_]+(?:['’][A-Za-z]+)?", unit):
        return max(1, math.ceil(len(unit) / 4))
    return 1


def split_text_by_tokens(text: str, max_tokens: int, overlap_tokens: int = 0) -> list[str]:
    """영문 단어·한국어 문자 단위의 보수적 추정 토큰 수로 긴 텍스트를 나눕니다."""

    if max_tokens < 1:
        raise ValueError("max_tokens는 1 이상이어야 합니다.")
    matches = list(_UNIT_RE.finditer(text))
    if not matches:
        return []
    costs = [_unit_cost(match.group()) for match in matches]
    chunks: list[str] = []
    start = 0
    while start < len(matches):
        end = start
        token_total = 0
        while end < len(matches):
            cost = costs[end]
            if end > start and token_total + cost > max_tokens:
                break
            token_total += cost
            end += 1
            if token_total >= max_tokens:
                break
        if end == start:
            end += 1
        chunk = text[matches[start].start() : matches[end - 1].end()].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(matches):
            break

        next_start = end
        overlap_total = 0
        while next_start > start and overlap_total < overlap_tokens:
            next_start -= 1
            overlap_total += costs[next_start]
        start = max(start + 1, next_start)
    return chunks


def chunk_document(
    sections: list[SourceSection],
    max_tokens: int,
    overlap_tokens: int = 0,
) -> list[DocumentChunk]:
    """섹션·페이지 위치를 유지한 채 토큰 한도에 맞춰 입력 조각을 만듭니다."""

    raw_chunks: list[DocumentChunk] = []
    for section in sections:
        for text in split_text_by_tokens(section.text, max_tokens, overlap_tokens):
            raw_chunks.append(
                DocumentChunk(
                    index=len(raw_chunks),
                    section=section.name,
                    text=text,
                    page_start=section.page_start,
                    page_end=section.page_end,
                    estimated_tokens=estimate_tokens(text),
                )
            )

    # 인접한 짧은 섹션은 입력 크기 한도 안에서 함께 묶어 불필요한 모델 호출을 줄입니다.
    merged: list[DocumentChunk] = []
    for chunk in raw_chunks:
        if (merged and merged[-1].estimated_tokens + chunk.estimated_tokens <= max_tokens
                and merged[-1].page_start == chunk.page_start and merged[-1].page_end == chunk.page_end):
            previous = merged[-1]
            names = list(dict.fromkeys(previous.section.split(" / ") + [chunk.section]))
            starts = [page for page in (previous.page_start, chunk.page_start) if page is not None]
            ends = [page for page in (previous.page_end, chunk.page_end) if page is not None]
            merged[-1] = DocumentChunk(
                index=previous.index,
                section=" / ".join(names),
                text=f"{previous.text}\n\n{chunk.text}",
                page_start=min(starts) if starts else None,
                page_end=max(ends) if ends else None,
                estimated_tokens=estimate_tokens(f"{previous.text}\n\n{chunk.text}"),
            )
        else:
            merged.append(
                DocumentChunk(
                    index=len(merged),
                    section=chunk.section,
                    text=chunk.text,
                    page_start=chunk.page_start,
                    page_end=chunk.page_end,
                    estimated_tokens=chunk.estimated_tokens,
                )
            )
    return [
        DocumentChunk(i, item.section, item.text, item.page_start, item.page_end, item.estimated_tokens)
        for i, item in enumerate(merged)
    ]


def select_standard_sections(sections: list[SourceSection]) -> tuple[list[SourceSection], list[str]]:
    """표준 분석에 필요한 중심 섹션을 고르고 식별되지 않거나 생략된 구간을 기록합니다."""
    categories = {
        "abstract": ("abstract", "초록"),
        "methods": ("method", "material", "statistical analysis", "estimation", "방법", "통계 분석"),
        "results": ("result", "finding", "결과"),
        "conclusion": ("conclusion", "summary", "결론"),
        "theory": ("theory", "theoretical", "asymptotic", "이론"),
        "simulation": ("simulation", "시뮬레이션"),
        "data_analysis": ("data analysis", "application", "case study", "real data", "자료 분석"),
    }
    def category(name: str) -> str | None:
        lowered = name.casefold()
        for label, anchors in categories.items():
            if any(anchor in lowered for anchor in anchors):
                return label
        return None

    selected = [section for section in sections if category(section.name) is not None]
    if not selected:
        return sections, ["섹션 구분 불확실: 원문 전체를 유지함"]
    selected_categories = {category(section.name) for section in selected}
    omitted = sorted({section.name for section in sections if section not in selected})
    omitted.extend(f"{label} 섹션을 PDF에서 식별하지 못함" for label in categories
                   if label in {"abstract", "methods", "results", "conclusion"}
                   and label not in selected_categories)
    return selected, omitted
