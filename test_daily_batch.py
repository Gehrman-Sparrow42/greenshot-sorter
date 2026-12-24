import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import daily_batch
from routing import Route, Routing


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "archive"
        self.root.mkdir()
        self.state = Path(self.temp.name) / "state.json"
        self.patcher = patch.object(daily_batch, "STATE_FILE", self.state)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.route = Route(("Browser", "Unsorted"), "unknown", True)
        self.path = self.root / "image.png"
        self.path.write_bytes(b"capture")

    def test_persistence_and_midnight_catchup(self):
        with patch.object(daily_batch, "today", return_value="2026-11-04"):
            daily_batch.enqueue(self.root, self.path, "title", self.route)
            daily_batch.enqueue(self.root, self.path, "title", self.route)
        self.assertIsNone(
            daily_batch.claim(
                self.root, now=datetime(2026, 11, 4, 20, 59, tzinfo=timezone.utc)
            )
        )
        # A longer configured interval defers the days in between.
        with patch.dict("os.environ", {"GREENSHOT_FLASH_INTERVAL_DAYS": "3"}):
            for day in (5, 6):
                self.assertIsNone(
                    daily_batch.claim(
                        self.root, now=datetime(2026, 11, day, 9, tzinfo=timezone.utc)
                    )
                )
        pending = daily_batch.claim(
            self.root, now=datetime(2026, 11, 7, 9, tzinfo=timezone.utc)
        )
        self.assertEqual(len(pending), 1)
        self.assertIsNone(
            daily_batch.claim(
                self.root, now=datetime(2026, 11, 7, 10, tzinfo=timezone.utc)
            )
        )
        self.assertEqual(
            len(
                daily_batch.claim(
                    self.root,
                    now=datetime(2026, 11, 7, 10, tzinfo=timezone.utc),
                    force=True,
                )
            ),
            1,
        )

    def test_recovery_after_move_before_queue_save(self):
        folder = self.root / "Browser" / "Unsorted"
        folder.mkdir(parents=True)
        path = folder / "2026-11-04 12_00_00-Mystery - Firefox.png"
        path.write_bytes(b"image")
        router = Routing(self.root)
        daily_batch.recover(self.root, self.root / "Unsorted", router)
        self.assertEqual(len(daily_batch.claim(self.root, force=True)), 1)
        daily_batch.recover(self.root, self.root / "Unsorted", router)
        self.assertEqual(len(daily_batch.claim(self.root, force=True)), 1)

    def test_damaged_state_is_set_aside_and_rebuilt(self):
        router = Routing(self.root)
        unsorted = self.root / "Browser" / "Unsorted"
        unsorted.mkdir(parents=True)
        capture = unsorted / "2026-11-04 12_00_00-Mystery - Firefox.png"
        capture.write_bytes(b"capture")
        for damage in (b"{cut off", b"\xff\xfe", b"[]", b""):
            self.state.write_bytes(damage)
            with self.assertLogs("daily_batch", "ERROR"):
                daily_batch.recover(self.root, self.root / "Unsorted", router)
            damaged = self.state.with_name("state.json.corrupt")
            self.assertEqual(damaged.read_bytes(), damage)
            self.assertIn(
                str(capture), daily_batch.claim(self.root, force=True)
            )

    def test_retry_and_collision(self):
        daily_batch.enqueue(self.root, self.path, "title", self.route)
        pending = daily_batch.claim(self.root, force=True)
        classifier = Mock()
        classifier.resolve.return_value = self.route
        daily_batch.run(
            self.root, self.root / "Unsorted", Routing(self.root), pending, classifier
        )
        self.assertEqual(len(daily_batch.claim(self.root, force=True)), 1)
        folder = self.root / "Browser" / "Docs"
        folder.mkdir(parents=True)
        (folder / self.path.name).write_bytes(b"existing")
        classifier.resolve.return_value = Route(("Browser", "Docs"), "resolved")
        daily_batch.run(
            self.root, self.root / "Unsorted", Routing(self.root), pending, classifier
        )
        self.assertEqual((folder / "image_1.png").read_bytes(), b"capture")
        self.assertEqual((folder / "image.png").read_bytes(), b"existing")
        self.assertEqual(daily_batch.claim(self.root, force=True), {})

    def test_missing_and_replaced_files_are_pruned_before_model_call(self):
        other = self.root / "missing.png"
        other.write_bytes(b"gone")
        daily_batch.enqueue(self.root, self.path, "old title", self.route)
        daily_batch.enqueue(self.root, other, "missing", self.route)
        pending = daily_batch.claim(self.root, force=True)
        other.unlink()
        self.path.write_bytes(b"a replacement with different size")
        classifier = Mock()
        daily_batch.run(
            self.root, self.root / "Unsorted", Routing(self.root), pending, classifier
        )
        classifier.resolve.assert_not_called()
        self.assertEqual(daily_batch.claim(self.root, force=True), {})

    def test_unavailable_model_retains_queue_and_releases_claim(self):
        daily_batch.enqueue(self.root, self.path, "title", self.route)
        pending = daily_batch.claim(self.root, force=True)
        classifier = Mock()
        classifier.resolve.return_value = self.route
        classifier.retry_at = time.monotonic() + 300
        daily_batch.run(
            self.root, self.root / "Unsorted", Routing(self.root), pending, classifier
        )
        entry = daily_batch._load()["roots"][str(self.root.resolve())]
        self.assertEqual(entry["failures"], 1)
        self.assertEqual(len(daily_batch.claim(self.root, force=True)), 1)

    def test_locally_resolved_pending_item_reroutes_without_classifier(self):
        (self.root / "Games" / "Apex Legends").mkdir(parents=True)
        unsorted = self.root / "Unsorted"
        unsorted.mkdir()
        capture = unsorted / "2026-11-29 14_28_21-Apex Legends.png"
        capture.write_bytes(b"apex")
        daily_batch.enqueue(self.root, capture, "Apex Legends", Route((), "unknown", True))
        pending = daily_batch.claim(self.root, force=True)
        classifier = Mock()
        daily_batch.run(
            self.root, unsorted, Routing(self.root), pending, classifier
        )
        classifier.resolve.assert_not_called()
        self.assertFalse(capture.exists())
        self.assertTrue((self.root / "Games" / "Apex Legends" / capture.name).is_file())
        self.assertEqual(daily_batch.claim(self.root, force=True), {})


if __name__ == "__main__":
    unittest.main()
