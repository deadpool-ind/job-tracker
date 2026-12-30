import asyncio
import importlib.util
import json
import os
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless
from unittest.mock import patch

import httpx
from gemma import generate, ranking_prefix


class RankingPrefix(IsolatedAsyncioTestCase):
    async def test_scope_and_cleanup(self):
        calls = []

        def send(request):
            calls.append((request.url.path, json.loads(request.content)))
            return httpx.Response(200, json={"response": "ok"})

        async with httpx.AsyncClient(base_url="http://local/generate",
                                     transport=httpx.MockTransport(send)) as client:
            with patch.dict(os.environ, PROMPT_CACHE="1"):
                async with ranking_prefix(client, "résumé"):
                    await asyncio.gather(*(generate(client, "résumé" + job) for job in "AB"))
                with self.assertRaises(asyncio.CancelledError):
                    async with ranking_prefix(client, "résumé"):
                        await generate(client, "résuméC")
                        raise asyncio.CancelledError
            with patch.dict(os.environ, PROMPT_CACHE="0"):
                async with ranking_prefix(client, "résumé"):
                    await generate(client, "résuméD")
        self.assertEqual(len(calls), 6)
        first = calls[0][1]["prefix_scope"]
        self.assertEqual(calls[1][1]["prefix_scope"], first)
        self.assertEqual(calls[1][1]["prefix_chars"], 6)
        self.assertEqual(calls[2], ("/generate/clear-prefix", {"scope": first}))
        second = calls[3][1]["prefix_scope"]
        self.assertNotEqual(second, first)
        self.assertEqual(calls[4], ("/generate/clear-prefix", {"scope": second}))
        self.assertNotIn("prefix_scope", calls[5][1])


HOST = Path.home() / "models" / "prefix_cache.py"


@skipUnless(HOST.exists(), "Local Qwen host unavailable")
class PrefixState(TestCase):
    def test_reuse_and_eviction(self):
        spec = importlib.util.spec_from_file_location("host_prefix", HOST)
        host = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(host)
        cache = host.PrefixCache()
        state = cache.get("a", (1,), object)
        self.assertIs(cache.get("a", (1,), object), state)
        other = cache.get("b", (1,), object)
        self.assertIsNot(other, state)
        self.assertIsNot(cache.get("b", (2,), object), other)
        cache.clear("b")
        self.assertIsNone(cache.entry)
        cache.get("a", (1,), lambda: cache.clear("a"))
        self.assertIsNone(cache.entry)
        self.assertEqual(host.shared_tokens([[1, 2, 3]], [[[0, 1], [1, 4], [4, 5]]], [3]), (1,))
