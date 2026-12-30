import json
import os
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from collect import collect
from job_agent import fetch_jobs
from test.test_collect import JOB, NOW


class PublicationTests(TestCase):
    @patch("collect.fetch")
    def test_calendar_overlap_and_naive_utc(self, fetch):
        for value, expected in [
            ("2025-12-31", False), ("2026-01-01", True), ("2026-01-02", True),
            ("2026-01-03", False), ("2026-01-01T07:59:59", False),
            ("2026-01-01 08:00:00", True), ("bad", False),
        ]:
            with self.subTest(value=value):
                fetch.return_value = {"jobs":[dict(JOB, publishedAt=value)]}
                jobs, failed = collect(["demo"], now=NOW)
                self.assertFalse(failed)
                self.assertEqual(bool(jobs), expected)
                if expected and len(value) == 10:
                    self.assertEqual(jobs[0]["publishedAt"], value)
                    self.assertEqual(jobs[0]["freshnessBasis"], "date")
                elif expected:
                    self.assertEqual(jobs[0]["freshnessBasis"], "assumed_utc")

    @patch("collect.fetch")
    def test_undated_job_expires(self, fetch):
        row = dict(JOB)
        del row["publishedAt"]
        fetch.return_value = {"jobs":[row]}
        history = {}
        for hours in (0, 12, 24, 25, 72):
            jobs, _ = collect(["demo"], now=NOW+timedelta(hours=hours), first_seen=history)
            self.assertEqual(bool(jobs), hours <= 24)
            if jobs:
                self.assertIsNone(jobs[0]["publishedAt"])
                self.assertEqual(jobs[0]["firstSeenAt"], NOW.isoformat())

    @patch("sources.download")
    def test_akamai_listing_date_fallback(self, download):
        page = {"Offset":0, "TotalJobsCount":2, "requisitionList":[
            {"Id":"1","Title":"First","PostedDate":"2026-01-02"},
            {"Id":"2","Title":"Second"}]}
        with patch("sources.datetime") as clock:
            clock.now.return_value = NOW
            download.side_effect = [json.dumps({"items":[row]}) for row in (page, {}, {})]
            jobs, failed = collect(["https://jobs.akamai.com/en/sites/CX_1"], now=NOW)
        self.assertFalse(failed)
        self.assertEqual([j["publishedAt"] for j in jobs], ["2026-01-02", None])

    @patch("job_agent.load_sources", return_value=["demo"])
    @patch("collect.fetch", return_value={"jobs":[dict(JOB, publishedAt=" ")]})
    def test_refresh_retains_discovery_after_snapshot_empties(self, fetch, sources):
        with TemporaryDirectory() as folder:
            snapshot = Path(folder)/"jobs.json"
            with patch("job_agent.SNAPSHOT", snapshot):
                self.assertEqual(fetch_jobs("")["total"], 1)
                index = snapshot.with_suffix(".first_seen.json")
                record = json.loads(index.read_text())
                index.write_text(json.dumps(dict.fromkeys(record, "2020-01-01T00:00:00+00:00")))
                for _ in range(2):
                    os.utime(snapshot, (1,1))
                    self.assertEqual(fetch_jobs("")["total"], 0)
