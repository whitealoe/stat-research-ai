"""시스템 상태 측정의 실제 메타데이터와 연결 점검을 검증합니다."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stat_research_ai.dashboard.health import inspect_system
from stat_research_ai.dashboard.jobs import JobQueue


class _Response:
    def __init__(self, status_code=200):
        self.status_code = status_code


class SystemHealthTests(unittest.TestCase):
    def test_health_reports_sqlite_resource_and_each_connection(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "state.sqlite"
            with JobQueue(db_path):
                pass
            with patch("stat_research_ai.dashboard.health.requests.get", return_value=_Response(200)) as get:
                result = inspect_system(db_path, "http://127.0.0.1:11434")
            self.assertEqual(result["sqlite"]["status"], "ok")
            self.assertEqual(result["ollama"]["status"], "ok")
            self.assertEqual(result["OpenAlex"]["status"], "ok")
            self.assertEqual(result["PubMed"]["status"], "ok")
            self.assertEqual(result["arXiv"]["status"], "ok")
            self.assertGreaterEqual(result["memory"]["available_gb"], 0)
            self.assertGreaterEqual(result["disk"]["free_gb"], 0)
            self.assertTrue(all(call.kwargs["allow_redirects"] is False for call in get.call_args_list))

    def test_health_does_not_follow_redirect_or_allow_nonlocal_ollama(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "state.sqlite"
            with JobQueue(db_path):
                pass
            with patch("stat_research_ai.dashboard.health.requests.get", return_value=_Response(302)):
                result = inspect_system(db_path, "https://remote.example:11434")
            self.assertEqual(result["ollama"]["status"], "blocked")
            self.assertEqual(result["OpenAlex"]["status"], "error")


if __name__ == "__main__":
    unittest.main()

