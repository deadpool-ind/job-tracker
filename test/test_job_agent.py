import json
import unittest
from unittest.mock import patch

from job_agent import search_jobs


class SearchTests(unittest.TestCase):
    @patch("job_agent.SNAPSHOT")
    def test_search(self, snapshot):
        snapshot.read_text.return_value = json.dumps(
            [{"title": "Engineer", "location": "Berlin"}] * 12
        )
        result = search_jobs("BERLIN engineer")
        self.assertEqual(result["total"], 12)
        self.assertEqual(len(result["jobs"]), 10)
        self.assertEqual(search_jobs("Paris"), {"total": 0, "jobs": []})
        self.assertEqual(search_jobs("")["total"], 12)

    @patch("job_agent.SNAPSHOT")
    def test_invalid_snapshot(self, snapshot):
        snapshot.read_text.return_value = "broken"
        self.assertIn("error", search_jobs(""))
        snapshot.read_text.side_effect = FileNotFoundError
        self.assertIn("error", search_jobs(""))


@patch("job_agent.last_fetch", lambda: None)
class LiveSearchTests(unittest.TestCase):
    @patch("job_agent.load_sources", return_value=["linear"])
    @patch("job_agent.collect")
    def test_fetch_and_display(self, collect, sources):
        from job_agent import fetch_jobs, display
        from io import StringIO

        job = dict(title="Engineer", company="Linear", location="Berlin",
                   jobUrl="https://example.org/job", applyUrl="https://example.org/apply")
        collect.return_value = ([job, dict(job, location="Paris")], True)
        result = fetch_jobs("linear berlin", save=False)
        collect.assert_called_once_with(["linear"])
        self.assertEqual(result["jobs"], [job])
        self.assertIn("warning", result)
        with patch("sys.stdout", new_callable=StringIO) as output, patch("sys.stderr"):
            self.assertEqual(display(result), 0)
            self.assertIn(job["jobUrl"], output.getvalue())
            self.assertIn(job["applyUrl"], output.getvalue())

    @patch("job_agent.load_sources", return_value=["linear"])
    @patch("job_agent.collect", return_value=([], True))
    def test_failure_is_not_zero_matches(self, collect, sources):
        from job_agent import fetch_jobs
        self.assertIn("error", fetch_jobs(""))


class SnapshotTests(unittest.TestCase):
    def test_cache(self):
        import os
        import time
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from job_agent import fetch_jobs

        rows = [dict(title="Engineer", location=x, board="test", jobUrl="https://example.org",
                     applyUrl="https://example.org") for x in ["Paris", "London"]]
        with TemporaryDirectory() as folder, patch("job_agent.collect", return_value=(rows, False)) as collect:
            path = Path(folder) / "jobs.json"
            with patch("job_agent.SNAPSHOT", path):
                self.assertEqual(fetch_jobs("Paris")["total"], 1)
                stamp = time.time() - 86390
                os.utime(path, (stamp, stamp))
                before = path.stat().st_mtime_ns
                self.assertEqual(fetch_jobs("London")["jobs"], rows[1:])
                self.assertEqual(fetch_jobs("")["total"], 2)
                self.assertEqual(path.stat().st_mtime_ns, before)
                collect.assert_called_once()
                stamp = time.time() - 86400
                os.utime(path, (stamp, stamp))
                fetch_jobs("")
                self.assertEqual(collect.call_count, 2)
                path.write_text("broken")
                collect.return_value = ([], False)
                fetch_jobs("")
                self.assertTrue(fetch_jobs("")["cached"])
                self.assertEqual(collect.call_count, 3)


class CancellationTests(unittest.TestCase):
    def test_cancelled_fetch_keeps_previous_snapshot(self):
        from concurrent.futures import CancelledError
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from threading import Event
        from sources import stop_signal
        import job_agent

        signal = Event()
        token = stop_signal.set(signal)
        try:
            with TemporaryDirectory() as folder:
                snapshot = Path(folder) / "jobs.json"
                snapshot.write_text("previous")
                with patch("job_agent.SNAPSHOT", snapshot):
                    signal.set()
                    with self.assertRaises(CancelledError):
                        job_agent.save_snapshot([])
                    self.assertEqual(snapshot.read_text(), "previous")
        finally:
            stop_signal.reset(token)
