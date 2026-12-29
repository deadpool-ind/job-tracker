import json
import os
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
from google.adk.runners import InMemoryRunner

from gemma import model_client
from job_agent import create_agent


@patch("gemma.load_dotenv", lambda path: None)
@patch.dict(os.environ, {"API_KEY":"dummy", "MODEL_AUTH_HEADER":"Authorization"})
class GenerateTests(IsolatedAsyncioTestCase):
    async def test_adk_transport(self):
        for url in ("http://localhost", "http://localhost/generate/"):
            with patch.dict(os.environ, MODEL_URL=url):
                runner = InMemoryRunner(agent=create_agent("router", "Route intent"))
                async def send(client, request, **kwargs):
                    self.assertEqual(str(request.url), "http://localhost/generate")
                    self.assertEqual(request.headers["X-API-Key"], "dummy")
                    self.assertNotIn("Authorization", request.headers)
                    prompt = json.loads(request.content)["prompt"]
                    self.assertIn("Route intent", prompt)
                    self.assertIn("find jobs", prompt)
                    return httpx.Response(200, json={"generated_text":"fetch"}, request=request)
                try:
                    with patch.object(httpx.AsyncClient, "send", send):
                        result = await runner.run_debug("find jobs", quiet=True)
                    self.assertEqual(result[-1].content.parts[0].text, "fetch")
                finally:
                    await runner.close()

    async def test_shared_model_client(self):
        with patch.dict(os.environ, MODEL_URL="http://localhost"):
            async with model_client() as client:
                self.assertEqual(client.headers["X-API-Key"], "dummy")
