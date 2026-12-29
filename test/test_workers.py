import asyncio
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
