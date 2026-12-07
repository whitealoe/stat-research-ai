"""논문 본문 분할과 페이지 근거 보존 동작을 검사합니다."""

import unittest

from stat_research_ai.analysis.documents import (
    SourceSection,
    chunk_document,
    estimate_tokens,
    get_source_sections,
    split_text_by_tokens,
)


class DocumentChunkTests(unittest.TestCase):
    def test_source_pages_keep_section_and_page_numbers(self):
        scope, sections = get_source_sections(
            {"pages_json": '[{"page": 3, "section": "Methods", "text": "Cox model."}]'}
        )
        self.assertEqual(scope, "full_text")
        self.assertEqual(sections[0].name, "Methods")
        self.assertEqual((sections[0].page_start, sections[0].page_end), (3, 3))

    def test_long_text_is_split_with_overlap_and_token_limit(self):
        text = " ".join(f"statistical method {i}" for i in range(80))
        chunks = split_text_by_tokens(text, max_tokens=24, overlap_tokens=4)
        self.assertGreater(len(chunks), 2)
        self.assertTrue(all(estimate_tokens(chunk) <= 24 for chunk in chunks))
        self.assertTrue(any(set(chunks[i].split()) & set(chunks[i + 1].split()) for i in range(len(chunks) - 1)))

    def test_section_chunks_preserve_page_and_heading(self):
        sections = [
            SourceSection("Results", "The event rate was 12 percent. " * 30, 5, 6),
            SourceSection("Discussion", "The study has limitations. " * 30, 7, 8),
        ]
        chunks = chunk_document(sections, max_tokens=25, overlap_tokens=3)
        self.assertGreater(len(chunks), 2)
        self.assertTrue(all(chunk.estimated_tokens <= 25 for chunk in chunks))
        self.assertTrue(all(chunk.page_start is not None and chunk.page_end is not None for chunk in chunks))
        self.assertIn("Results", {name for chunk in chunks for name in chunk.section.split(" / ")})
        self.assertIn("Discussion", {name for chunk in chunks for name in chunk.section.split(" / ")})


if __name__ == "__main__":
    unittest.main()
