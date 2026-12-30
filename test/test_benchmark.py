import io
import json
from contextlib import redirect_stdout
from unittest import TestCase
from unittest.mock import patch

import benchmark
from scoring import WEIGHTS


class BenchmarkTests(TestCase):
    def test_sample_covers_short_and_long(self):
        jobs = [{"description": "x" * i} for i in reversed(range(9))]
        self.assertEqual([len(j["description"]) for j in benchmark.sample(jobs, 3)], [1, 4, 7])
        self.assertEqual(len(benchmark.sample(jobs, 50)), 9)
        self.assertEqual(benchmark.sample([], 3), [])

    def test_invalid_output_is_counted_and_never_printed(self):
        score = dict(best_matching_role=benchmark.ROLES[0], confidence="high",
                     eligibility="MET", scores=dict.fromkeys(WEIGHTS, 4))
        metrics = dict(seconds=2, inputs=100, outputs=20, first_ms=10,
                       load_s=5, peak_rss_mib=150, active_mib=90)
        with patch("benchmark.subprocess.Popen") as popen, redirect_stdout(io.StringIO()) as out:
            child = popen.return_value.__enter__.return_value
            child.returncode = 0
            child.stdout = [json.dumps(dict(metrics, answer=answer))
                            for answer in [json.dumps(score), "sensitive output"]]
            rows = benchmark.measure("mlx", ["private"]*2, [{"title":"API"}]*2, 256)
        self.assertEqual([r["score"] for r in rows], [80, None])
        self.assertIn("valid/min=15.00", out.getvalue())
        self.assertNotIn("sensitive", out.getvalue())
        self.assertNotIn("private", out.getvalue())

    def test_identical_prompts_and_score_comparison(self):
        rows = [[dict(inputs=15, score=80, seconds=1)], [dict(inputs=15, score=75, seconds=2)]]
        with patch("sys.argv", ["benchmark.py", "--jobs", "1"]), patch(
                "benchmark.Path.read_text", return_value='[{"title":"API"}]'), patch(
                "benchmark.measure", side_effect=rows) as measure, redirect_stdout(io.StringIO()) as out:
            benchmark.main()
        self.assertEqual(measure.call_args_list[0].args[1:], measure.call_args_list[1].args[1:])
        self.assertIn("2.00x", out.getvalue())
        self.assertIn("5.0 points", out.getvalue())
