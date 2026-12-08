"""영속 작업 큐의 상태 전이와 장애 복구 테스트."""

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from stat_research_ai.dashboard.jobs import JobQueue
from stat_research_ai.dashboard.app import _queued_job_handler


class JobQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "jobs.sqlite"
        self.queue = JobQueue(self.path)

    def tearDown(self):
        self.queue.close()
        self.temp.cleanup()

    def test_enqueue_idempotency_and_single_running_item(self):
        payload = {"model": "qwen3:8b"}
        items = [{"item_key": f"p{i}", "paper_id": f"p{i}"} for i in range(2)]
        job_id, created = self.queue.enqueue("analysis", payload, items)
        duplicate_id, created_again = self.queue.enqueue("analysis", payload, items)
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(job_id, duplicate_id)

        first = self.queue.claim_next()
        self.assertEqual(first["item"]["paper_id"], "p0")
        self.assertIsNone(self.queue.claim_next(), "실행 중에는 두 번째 항목을 동시에 claim하지 않아야 합니다.")
        self.queue.complete_item(job_id, first["item_id"], result={"cached": True}, elapsed_seconds=2.0)
        second = self.queue.claim_next()
        self.assertEqual(second["item"]["paper_id"], "p1")
        self.queue.complete_item(job_id, second["item_id"], elapsed_seconds=3.0)
        job = self.queue.list_jobs()[0]
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["completed_items"], 2)
        self.assertAlmostEqual(job["eta_seconds"], 0.0)

    def test_other_job_cannot_run_while_any_item_is_running(self):
        first_job, _ = self.queue.enqueue("analysis", {}, [{"item_key": "a"}])
        self.queue.enqueue("search", {}, [{"item_key": "b"}])
        first = self.queue.claim_next()
        self.assertEqual(first["job_id"], first_job)
        self.assertIsNone(self.queue.claim_next(), "다른 작업 종류도 현재 단일 worker 항목이 끝날 때까지 대기해야 합니다.")

    def test_cancel_running_job_stops_at_safe_boundary(self):
        job_id, _ = self.queue.enqueue("analysis", {}, [{"item_key": "a"}, {"item_key": "b"}])
        current = self.queue.claim_next()
        self.assertEqual(self.queue.request_cancel(job_id), "cancel_requested")
        self.assertTrue(self.queue.cancellation_requested(job_id))
        self.queue.complete_item(job_id, current["item_id"], result={"preserved": True})
        job = self.queue.list_jobs()[0]
        self.assertEqual(job["status"], "cancelled")
        self.assertEqual(job["completed_items"], 1)
        self.assertEqual(job["cancelled_items"], 1)
        self.assertEqual(job["items"][0]["result"], {"preserved": True})

    def test_pending_cancel_and_retry_only_failed_items(self):
        job_id, _ = self.queue.enqueue("analysis", {}, [{"item_key": "ok"}, {"item_key": "bad"}, {"item_key": "later"}])
        one = self.queue.claim_next()
        self.queue.complete_item(job_id, one["item_id"])
        two = self.queue.claim_next()
        self.queue.fail_item(job_id, two["item_id"], "model timeout", elapsed_seconds=4.0)
        three = self.queue.claim_next()
        self.queue.complete_item(job_id, three["item_id"])
        self.assertEqual(self.queue.list_jobs()[0]["status"], "failed")
        retry_id, created = self.queue.retry_failed(job_id)
        self.assertTrue(created)
        retry_job = next(row for row in self.queue.list_jobs() if row["job_id"] == retry_id)
        self.assertEqual(retry_job["total_items"], 1)
        self.assertEqual(retry_job["items"][0]["item_key"], "bad")
        pending_id, _ = self.queue.enqueue("search", {}, [{"item_key": "search"}])
        self.assertEqual(self.queue.request_cancel(pending_id), "cancelled")
        self.assertEqual(next(row for row in self.queue.list_jobs() if row["job_id"] == pending_id)["status"], "cancelled")

    def test_restart_recovery_requeues_running_item_and_preserves_completed(self):
        job_id, _ = self.queue.enqueue("analysis", {}, [{"item_key": "done"}, {"item_key": "interrupted"}])
        first = self.queue.claim_next()
        self.queue.complete_item(job_id, first["item_id"], result={"saved": 1})
        second = self.queue.claim_next()
        self.assertEqual(second["item"]["item_key"], "interrupted")
        self.queue.close()

        recovered = JobQueue(self.path)
        try:
            self.assertEqual(recovered.recover_interrupted(), 1)
            job = recovered.list_jobs()[0]
            self.assertEqual(job["status"], "pending")
            self.assertEqual([item["status"] for item in job["items"]], ["completed", "pending"])
            self.assertEqual(job["items"][0]["result"], {"saved": 1})
            again = recovered.claim_next()
            self.assertEqual(again["item"]["item_key"], "interrupted")
        finally:
            recovered.close()
            self.queue = JobQueue(self.path)

    def test_concurrent_duplicate_enqueue_returns_one_active_job(self):
        barrier = threading.Barrier(2)
        results = []

        def enqueue():
            queue = JobQueue(self.path)
            try:
                barrier.wait()
                results.append(queue.enqueue("search", {"q": "survival"}, [{"item_key": "search"}]))
            finally:
                queue.close()

        threads = [threading.Thread(target=enqueue) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(len({job_id for job_id, _ in results}), 1)
        self.assertEqual(sum(1 for _, created in results if created), 1)

    def test_dashboard_worker_delegates_analysis_to_existing_service(self):
        config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
        config["database"]["path"] = str(self.path)
        config_path = Path(self.temp.name) / "config.yaml"
        config_path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        handler = _queued_job_handler(self.path, config_path)
        claimed = {"job_type": "analysis", "payload": {},
                   "item": {"paper_id": "paper-1", "model": "qwen3:8b", "scope": "abstract"}}
        with patch("stat_research_ai.dashboard.app.summarize_paper", return_value={
            "model": "qwen3:8b", "analysis_scope": "abstract"}) as summarize:
            result = handler(claimed)
        summarize.assert_called_once()
        self.assertEqual(result["paper_id"], "paper-1")
        self.assertEqual(result["model"], "qwen3:8b")


if __name__ == "__main__":
    unittest.main()

