"""Phase 2.5.1 장애주입 회귀: 외부 서비스 대신 격리 localhost와 SQLite를 사용합니다."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from stat_research_ai.dashboard.jobs import JobQueue
from stat_research_ai.sources.pubmed import PubMedAdapter, PubMedError


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self.content = body
        self.headers = {"Retry-After": "0"}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def get(self, *_args, **_kwargs):
        self.calls += 1
        next_response = self.responses.pop(0)
        if isinstance(next_response, Exception):
            raise next_response
        return next_response


class Phase251RecoveryTests(unittest.TestCase):
    def test_local_api_429_and_5xx_retry_then_recover(self):
        session = FakeSession([FakeResponse(429, b"slow down"), FakeResponse(503, b"unavailable"),
                               FakeResponse(200, b"<eSearchResult/>")])
        with patch("stat_research_ai.sources.pubmed.BASE_URL", "https://isolated.invalid"):
            adapter = PubMedAdapter(timeout_seconds=1, max_retries=2, session=session)
            root = adapter._get_xml("esearch", {"db": "pubmed"})
        self.assertEqual(root.tag, "eSearchResult")
        self.assertEqual(adapter.api_calls, 3)
        self.assertEqual(adapter.retries, 2)

    def test_local_api_timeout_is_reported_without_external_api_request(self):
        session = FakeSession([requests.Timeout("simulated connection timeout")])
        with patch("stat_research_ai.sources.pubmed.BASE_URL", "https://isolated.invalid"):
            adapter = PubMedAdapter(timeout_seconds=0.02, max_retries=0, session=session)
            with self.assertRaises(PubMedError):
                adapter._get_xml("esearch", {"db": "pubmed"})
        self.assertEqual(adapter.api_calls, 0)

    def test_worker_process_crash_recovery_preserves_completed_and_deduplicates(self):
        with tempfile.TemporaryDirectory(prefix="phase251-worker-") as temp:
            db = Path(temp) / "isolated.sqlite"
            setup = """
import os, sys, time
from stat_research_ai.dashboard.jobs import JobQueue, start_worker
q = JobQueue(sys.argv[1])
q.enqueue('analysis', {'model':'test'}, [{'item_key':'done'}, {'item_key':'interrupted'}], idempotency_key='same-work')
q.close()
def handle(claimed):
    if claimed['item']['item_key'] == 'done':
        return {'analysis':'preserved'}
    open(sys.argv[2], 'w').write('running')
    time.sleep(60)
start_worker(sys.argv[1], handle, poll_seconds=0.01)
deadline = time.monotonic() + 5
while not os.path.exists(sys.argv[2]) and time.monotonic() < deadline:
    time.sleep(0.01)
assert os.path.exists(sys.argv[2]), 'worker did not enter running handler'
os._exit(0)
"""
            marker = Path(temp) / "worker-running"
            result = subprocess.run([sys.executable, "-c", setup, str(db), str(marker)], capture_output=True, text=True,
                                    timeout=10, env={**os.environ, "PYTHONPATH": str(Path("src").resolve())})
            self.assertEqual(result.returncode, 0, result.stderr)
            with JobQueue(db) as queue:
                job_id = queue.list_jobs()[0]["job_id"]
                self.assertEqual(queue.recover_interrupted(), 1)
                job = next(row for row in queue.list_jobs() if row["job_id"] == job_id)
                self.assertEqual([item["status"] for item in job["items"]], ["completed", "pending"])
                self.assertEqual(job["items"][0]["result"], {"analysis": "preserved"})
                second_job, created = queue.enqueue("analysis", {}, [{"item_key":"x"}], idempotency_key="active-key")
                duplicate, created_again = queue.enqueue("analysis", {}, [{"item_key":"x"}], idempotency_key="active-key")
                self.assertTrue(created)
                self.assertFalse(created_again)
                recovered_item = queue.claim_next()
                self.assertEqual(recovered_item["item"]["item_key"], "interrupted")
                queue.complete_item(job_id, recovered_item["item_id"], result={"recovered": True})
                claimed = queue.claim_next()
                self.assertEqual(claimed["job_id"], second_job)
                queue.complete_item(claimed["job_id"], claimed["item_id"], result={"recovered": True})
                self.assertEqual(queue.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")


if __name__ == "__main__":
    unittest.main()
