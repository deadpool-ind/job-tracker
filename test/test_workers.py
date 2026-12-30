import asyncio
import httpx
from scout_log import progress
import importlib.util
import os
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch

from personalized_agent import rank_jobs

HOST_QUEUE = Path.home() / "models" / "batching.py"


class RankingWorkers(IsolatedAsyncioTestCase):
    @patch.dict(os.environ, RANKING_WORKERS="2")
    async def test_length_order_preserves_ties(self):
        jobs = [{"description": "x"*n} for n in (50, 5, 40, 10)]
        seen = []

        async def assess(index, *args):
            seen.append(index)
            return SimpleNamespace(overall_score=80)

        with patch("personalized_agent.assess_job", assess):
            results = await rank_jobs(jobs, {}, None)
        self.assertEqual(seen, [2, 4, 3, 1])
        self.assertEqual([job for _, job in results], jobs)

    async def test_pool_and_stable_ties(self):
        active = peak = 0
        paired = asyncio.Event()
        jobs = [{"title":str(i)} for i in range(5)]

        async def assess(i, job, profile, client):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            if i == 1:
                await paired.wait()
            else:
                paired.set()
            await asyncio.sleep(0)
            active -= 1
            return SimpleNamespace(overall_score=90 if i == 4 else 80)

        with patch.dict(os.environ, RANKING_WORKERS="2"), patch("personalized_agent.assess_job", assess):
            results = await asyncio.wait_for(rank_jobs(jobs, {}, None), 2)
        self.assertEqual(peak, 2)
        self.assertEqual([j["title"] for _, j in results], ["3","0","1","2","4"])

    @patch.dict(os.environ, RANKING_QUEUE_SIZE="1", RANKING_WORKERS="2",
                RANKING_MAX_RETRIES="1", RANKING_RETRY_DELAY="0")
    async def test_full_queue_retries_and_dead_letters(self):
        counts = [0] * 6
        failed, status = [], {}

        async def assess(i, *args):
            counts[i-1] += 1
            if i == 3 or (i <= 2 and counts[i-1] == 1):
                raise httpx.ReadTimeout("timeout")
            if i == 4:
                httpx.Response(422, request=httpx.Request("POST", "http://local")).raise_for_status()
            return SimpleNamespace(overall_score=80)

        token = progress.set(status)
        try:
            jobs = [{"id": i} for i in range(1, 7)]
            with patch("personalized_agent.assess_job", assess):
                ranked = await asyncio.wait_for(rank_jobs(jobs, {}, None, dead_letters=failed), 2)
        finally:
            progress.reset(token)
        self.assertEqual(counts, [2, 2, 2, 1, 1, 1])
        self.assertEqual([j["id"] for _, j in ranked], [1, 2, 5, 6])
        self.assertEqual({j["job_id"] for j in failed}, {3, 4})
        self.assertEqual(status, dict(stage="ranking", total=6, completed=6, failed=2,
                                      active=0, pending=0, retrying=0))

    @patch.dict(os.environ, RANKING_QUEUE_SIZE="1", RANKING_WORKERS="1")
    async def test_auth_failure_cancels_blocked_producer(self):
        async def reject(*args):
            httpx.Response(401, request=httpx.Request("POST", "http://local")).raise_for_status()

        with patch("personalized_agent.assess_job", reject), self.assertRaises(httpx.HTTPStatusError):
            await asyncio.wait_for(rank_jobs([{}]*10, {}, None), 2)
        self.assertFalse(any(t.get_name().startswith("ranking-") for t in asyncio.all_tasks()))

    @patch.dict(os.environ, RANKING_QUEUE_SIZE="1")
    async def test_stop_cancels_all_workers(self):
        ready = asyncio.Event()
        active = set()
        started = []

        async def assess(i, *args):
            started.append(i)
            active.add(i)
            if len(active) == 3:
                ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                active.remove(i)

        with patch.dict(os.environ, RANKING_WORKERS="3"), patch("personalized_agent.assess_job", assess):
            task = asyncio.create_task(rank_jobs([{}]*10, {}, None))
            await asyncio.wait_for(ready.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertFalse(active)
        self.assertEqual(len(started), 3)


@skipUnless(HOST_QUEUE.exists(), "Local hosting scripts not installed")
class HostBatchTests(IsolatedAsyncioTestCase):
    async def test_length_buckets(self):
        spec = importlib.util.spec_from_file_location("host_batching", HOST_QUEUE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        lengths = {"a":100, "b":10, "c":101, "d":12, "e":11, "f":14}
        calls = []

        def generate(prompts, limit, **kwargs):
            calls.append((prompts, kwargs["prefix_scope"]))
            return [p.upper() for p in prompts]

        generate.prompt_lengths = lambda prompts, thinking: [lengths[p] for p in prompts]
        queue = module.GenerationQueue(generate, 2)
        futures = [queue.submit(SimpleNamespace(prompt=p, max_tokens=20, enable_thinking=False,
                   prefix_scope="one" if p in "abcd" else "two"), Event()) for p in lengths]
        pump = asyncio.create_task(queue.run())
        try:
            answers = await asyncio.wait_for(asyncio.gather(*futures), 2)
            self.assertEqual(answers, list("ABCDEF"))
            self.assertEqual(calls, [(["a","c"],"one"), (["b","d"],"one"), (["e","f"],"two")])
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)

    async def test_batch_routing(self):
        spec = importlib.util.spec_from_file_location("host_batching", HOST_QUEUE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        calls = []

        def generate(prompts, limit, **kwargs):
            calls.append((prompts, limit))
            return [p.upper() for p in prompts]

        queue = module.GenerationQueue(generate, 2)
        def submit(text, limit=20):
            request = SimpleNamespace(prompt=text, max_tokens=limit, enable_thinking=False)
            return queue.submit(request, Event())

        a, b, c, d, e, f = submit("a"), submit("b"), submit("c"), submit("d", 30), submit("e"), submit("f")
        e.cancel()
        pump = asyncio.create_task(queue.run())
        try:
            answers = await asyncio.wait_for(asyncio.gather(a,b,c,d,f), 2)
            self.assertEqual(answers, ["A","B","C","D","F"])
            self.assertEqual(calls, [(["a","b"],20),(["c"],20),(["d"],30),(["f"],20)])
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)
