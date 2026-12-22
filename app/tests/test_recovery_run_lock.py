from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from plantms_agent.application.run_lock import run_operation_lock
from plantms_agent.application.run_repository import RunRepository
from plantms_agent.domain.run_record import RunRecord
from plantms_agent.domain.sample_request import SampleRequest


class RecoveryRunLockTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="plantms-recovery-lock-")
        self.addCleanup(self.temporary.cleanup)
        self.repository = RunRepository(Path(self.temporary.name) / "runs")
        self.record = RunRecord(
            run_id="quiet-worker", status="running", updated_at=time.time() - 3600,
            request=SampleRequest(plant="citron", plant_part="peel", flower_state="nonflower",
                                  polarity="NEG", raw_file="synthetic.wiff",
                                  raw_scan_file="synthetic.wiff.scan", analysis_dir="synthetic-analysis"),
            artifacts={"completed_result": "preserved.csv"},
        )
        self.repository.save(self.record)

    def test_expired_heartbeat_is_not_recovered_while_worker_owns_lease(self) -> None:
        before = self.repository.state_path(self.record.run_id).read_bytes()
        with run_operation_lock(self.repository.run_dir(self.record.run_id)):
            self.assertEqual(self.repository.recover_stale(), [])
        self.assertEqual(self.repository.state_path(self.record.run_id).read_bytes(), before)
        self.assertEqual(self.repository.load(self.record.run_id).status, "running")

    def test_unowned_expired_worker_recovers_after_lease_release(self) -> None:
        with run_operation_lock(self.repository.run_dir(self.record.run_id)):
            self.assertEqual(self.repository.recover_stale(), [])
        self.assertEqual(self.repository.recover_stale(), [self.record.run_id])
        recovered = self.repository.load(self.record.run_id)
        self.assertEqual(recovered.status, "blocked")
        self.assertIn("interrupted_stale_worker", recovered.blockers)
        self.assertEqual(recovered.artifacts["completed_result"], "preserved.csv")

    def test_state_renewed_before_lease_acquisition_is_rechecked(self) -> None:
        @contextmanager
        def renew_before_recovery(run_dir: Path):
            with run_operation_lock(run_dir):
                self.record.updated_at = time.time()
                self.repository.save(self.record)
                yield

        with patch("plantms_agent.application.run_repository.run_operation_lock", renew_before_recovery):
            self.assertEqual(self.repository.recover_stale(), [])
        recovered = self.repository.load(self.record.run_id)
        self.assertEqual(recovered.status, "running")
        self.assertEqual(recovered.blockers, [])


if __name__ == "__main__":
    unittest.main()
