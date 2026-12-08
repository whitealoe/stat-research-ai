"""PDF 다운로드 보안·파싱·중복 저장 기본 동작 검사."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pymupdf

from stat_research_ai.analysis.summarizer import AnalysisStore
from stat_research_ai.pdf.fetcher import PDFDownloader, public_pdf_candidate
from stat_research_ai.pdf.parser import PyMuPDFParser, page_sections
from stat_research_ai.pdf.repository import PDFRepository
from stat_research_ai.dashboard.service import DashboardError, _pdf_parser
from stat_research_ai.pdf.security import UnsafePDFSource, validate_public_url


def sample_pdf() -> bytes:
    document = pymupdf.open()
    for number, heading in enumerate(("Introduction", "Methods", "Simulation", "Results", "References"), 1):
        page = document.new_page()
        page.insert_text((50, 70), "Repeated Header")
        page.insert_text((50, 120), heading)
        page.insert_text((50, 150), f"Page {number} describes a Cox regression model and results.")
        page.insert_text((50, 800), str(number))
    data = document.tobytes()
    document.close()
    return data


class PDFTests(unittest.TestCase):
    def test_ssrf_and_scheme_validation(self):
        for url in ("http://127.0.0.1/file.pdf", "http://localhost/file.pdf", "file:///etc/passwd", "https://user:pw@example.org/a.pdf", "https://example.org:80/a.pdf"):
            with self.subTest(url=url), self.assertRaises(UnsafePDFSource):
                validate_public_url(url)

    def test_only_explicit_open_access_candidate_is_selected(self):
        self.assertIsNone(public_pdf_candidate({"source": "openalex", "pdf_url": "https://example.org/a.pdf"}))
        self.assertEqual(public_pdf_candidate({"source": "openalex", "pdf_url": "https://example.org/a.pdf",
                                               "is_open_access": "True"}),
                         ("https://example.org/a.pdf", "openalex_oa"))
        self.assertEqual(public_pdf_candidate({"open_access": {"is_oa": True},
            "best_oa_location": {"pdf_url": "https://example.org/public.pdf"}}),
            ("https://example.org/public.pdf", "openalex_oa"))

    def test_parser_backend_is_selected_from_settings(self):
        self.assertIsInstance(_pdf_parser({"parser": "pymupdf"}), PyMuPDFParser)
        with self.assertRaisesRegex(DashboardError, "지원하지 않는 PDF 파서"):
            _pdf_parser({"parser": "unknown"})
        result = public_pdf_candidate({"arxiv_id": "2401.12345"})
        self.assertEqual(result, ("https://arxiv.org/pdf/2401.12345", "arxiv"))

    def test_parse_keeps_page_section_and_coordinates_and_reports_math_limits(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.pdf"
            path.write_bytes(sample_pdf())
            parsed = PyMuPDFParser().parse(str(path))
            self.assertEqual(parsed["page_count"], 5)
            self.assertIn("methods", [section["name"] for section in parsed["sections"]])
            self.assertTrue(parsed["pages"][0]["blocks"][0]["bbox"])
            self.assertEqual(parsed["equation_extraction"], "heuristic_text_only")
            self.assertTrue(any("수식·표·그림" in warning for warning in parsed["warnings"]))
            per_page = page_sections(parsed)
            self.assertTrue(all(row["page_start"] == row["page_end"] for row in per_page))

    def test_upload_is_hash_deduplicated_and_persisted(self):
        with tempfile.TemporaryDirectory() as folder:
            db = AnalysisStore(Path(folder) / "db.sqlite")
            paper_id = db.upsert_paper({"title": "Test paper"})
            downloader = PDFDownloader(Path(folder) / "pdf")
            data = sample_pdf()
            asset1 = downloader.save_upload(data, "one.pdf", "application/pdf")
            asset2 = downloader.save_upload(data, "two.pdf", "application/pdf")
            self.assertEqual(asset1.sha256, asset2.sha256)
            parsed = PyMuPDFParser().parse(str(asset1.path))
            repo = PDFRepository(db)
            first = repo.save(paper_id, asset1, parsed, "one.pdf")
            second = repo.save(paper_id, asset2, parsed, "two.pdf")
            self.assertEqual(first, second)
            self.assertEqual(repo.latest(paper_id)["status"], "parsed")
            self.assertEqual(db.connection.execute("SELECT COUNT(*) FROM paper_documents").fetchone()[0], 1)
            self.assertEqual(json.loads(db.connection.execute("SELECT parsed_json FROM paper_documents").fetchone()[0])["page_count"], 5)
            db.close()

    def test_redirect_to_loopback_and_invalid_upload_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            response = MagicMock()
            response.is_redirect = True
            response.headers = {"Location": "http://127.0.0.1/internal.pdf"}
            session = MagicMock()
            session.get.return_value.__enter__.return_value = response
            with patch("stat_research_ai.pdf.security.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("93.184.216.34", 443))]):
                downloader = PDFDownloader(Path(folder) / "pdf", session=session)
                with self.assertRaises(UnsafePDFSource):
                    downloader.download("https://example.org/public.pdf")
            self.assertEqual(session.get.call_count, 1)
            with self.assertRaises(UnsafePDFSource):
                downloader.save_upload(b"<html>not a pdf</html>", "paper.pdf", "application/pdf")


if __name__ == "__main__":
    unittest.main()
