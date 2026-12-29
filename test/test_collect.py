from datetime import datetime
import unittest
from unittest.mock import patch
from collect import collect

NOW = datetime.fromisoformat("2026-01-02T08:00:00Z")
JOB = dict(id="1", title="Engineer", location="Remote", isListed=True,
           publishedAt="2026-01-01T10:00:00+02:00",
           jobUrl="https://example.org/job", applyUrl="https://example.org/apply")


class CollectorTests(unittest.TestCase):
    @patch("collect.fetch")
    def test_description(self, fetch):
        fetch.return_value = {"jobs": [dict(JOB, description="&lt;p&gt;Build APIs&lt;/p&gt;")]}
        jobs, failed = collect(["one"], now=NOW)
        self.assertFalse(failed)
        self.assertEqual(jobs[0]["description"], "Build APIs")

    @patch("collect.fetch")
    def test_combines_boards_by_utc_date(self, fetch):
        fetch.side_effect = [{"jobs": [JOB]}, {"jobs": [
            dict(JOB, id="2", jobUrl="https://example.org/2", applyUrl="https://example.org/2", publishedAt="2026-01-01T09:00:00Z")]}]
        jobs, failed = collect(["one", "two", "one"], now=NOW)
        self.assertFalse(failed)
        self.assertEqual([j["board"] for j in jobs], ["two", "one"])
        self.assertEqual(jobs[1]["applyUrl"], JOB["applyUrl"])

    @patch("collect.fetch")
    @patch("sys.stderr")
    def test_partial_failure_and_invalid_rows(self, stderr, fetch):
        fetch.side_effect = [OSError(), {}, {"jobs": [
            dict(JOB, isListed=False), dict(JOB, applyUrl="javascript:void(0)"),
            dict(JOB, publishedAt="bad"), JOB]}]
        jobs, failed = collect(["offline", "invalid", "ok"], now=NOW)
        self.assertTrue(failed)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["board"], "ok")

    @patch("collect.fetch")
    def test_rolling_window(self, fetch):
        fetch.return_value = {"jobs": [
            JOB,  # exactly 24 hours old in UTC
            dict(JOB, id="old", publishedAt="2026-01-01T07:59:59.999999Z"),
            dict(JOB, id="now", jobUrl="https://example.org/now", applyUrl="https://example.org/now", publishedAt=NOW.isoformat()),
            dict(JOB, id="future", publishedAt="2026-01-02T08:00:01Z"),
        ]}
        jobs, failed = collect(["one"], now=NOW)
        self.assertFalse(failed)
        self.assertEqual([job["id"] for job in jobs], ["now", "1"])

    @patch("sources.download")
    def test_board_aliases_and_cross_source_duplicates(self, download):
        import json
        download.side_effect = [
            json.dumps({"jobs": [JOB, dict(JOB, jobUrl="https://other.org/job",
                                            applyUrl="https://other.org/apply")]}),
            json.dumps({"jobs": [{"id": 123, "title": "Engineer",
                                  "absolute_url": JOB["jobUrl"] + "/?gh_src=123",
                                  "first_published": JOB["publishedAt"]}]}),
            b'<script type="application/ld+json">{"@graph":[{"@type":"JobPosting",'
            b'"title":"Engineer","url":"/apply?utm_source=test",'
            b'"datePosted":"2026-01-01T08:00:00Z"}]}</script>',
        ]
        jobs, failed = collect(["linear", "https://jobs.ashbyhq.com/linear/",
                                "https://boards.greenhouse.io/example",
                                "https://example.org/careers"], now=NOW)
        self.assertFalse(failed)
        self.assertEqual(download.call_count, 3)
        self.assertEqual(len(jobs), 1)

    @patch("sources.download")
    def test_distinct_query_ids(self, download):
        import json
        download.return_value = json.dumps({"jobs": [
            {"id": i, "title": "Engineer", "absolute_url": f"https://example.org/?id={i}",
             "first_published": JOB["publishedAt"]} for i in [1, 2]]})
        jobs, failed = collect(["https://job-boards.greenhouse.io/company"], now=NOW)
        self.assertFalse(failed)
        self.assertEqual(len(jobs), 2)

    @patch("sources.download")
    def test_akamai_uses_exact_timestamp(self, download):
        import json
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        page = {"Offset": 0, "TotalJobsCount": 1, "requisitionList": [
            {"Id": "123", "Title": "Engineer", "PostedDate": now.date().isoformat()}]}
        download.side_effect = [json.dumps({"items": [page]}),
                                json.dumps({"items": [{"ExternalPostedStartDate": now.isoformat()}]})]
        jobs, failed = collect(["https://jobs.akamai.com/en/sites/CX_1/"], now=now)
        self.assertFalse(failed)
        self.assertTrue(jobs[0]["jobUrl"].endswith("/job/123"))

    def test_config(self):
        from collect import load_sources
        from pathlib import Path
        from sources import source_key
        with patch.object(Path, "read_text", return_value='["https://remoteok.com/api"]'):
            self.assertEqual(source_key(load_sources(Path("sources.json"))[0])[0], "remoteok")
        with patch.object(Path, "read_text", return_value='[null]'):
            with self.assertRaises(ValueError):
                load_sources(Path("sources.json"))

    @patch("sources.download")
    def test_public_feeds(self, download):
        import json
        download.side_effect = [
            json.dumps([{"legal": "metadata"}, {"position": "A", "url": "https://example.org/a",
                                               "date": NOW.isoformat()}]),
            json.dumps({"jobs": [{"jobTitle": "B", "url": "https://example.org/b",
                                  "pubDate": NOW.isoformat()}]}),
            json.dumps({"data": [{"title": "C", "url": "https://example.org/c",
                                  "created_at": int(NOW.timestamp())}]})]
        jobs, failed = collect(["https://remoteok.com/api", "https://jobicy.com/api/v2/remote-jobs",
                                "https://www.arbeitnow.com/api/job-board-api"], now=NOW)
        self.assertFalse(failed)
        self.assertEqual([j["title"] for j in jobs], ["A", "B", "C"])
