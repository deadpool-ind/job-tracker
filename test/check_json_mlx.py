"""Run with ~/models/.venv/bin/python. Tests only synthetic data."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys

from check_mlx_server import api, Connection, root

project = Path(__file__).resolve().parents[1]
schemas = json.loads(subprocess.check_output([project/'.venv/bin/python', '-c',
    'from personalized_agent import ResumeProfile, Ratings, Explanation; import json; '
    'print(json.dumps([m.model_json_schema() for m in (ResumeProfile, Ratings, Explanation)]))'], cwd=project))
schemas[1]["properties"]["best_matching_role"] = {"type":"string", "enum":["Engineer", "Analyst"]}


async def main():
    from unittest.mock import patch
    import os
    with patch.dict(os.environ, API_KEY="dummy", MODEL_BACKEND="mlx", MLX_MODEL_ID="",
                    CACHE_DIR=str(root/"cache"), MODEL_BATCH_SIZE="2"):
        async with api.lifespan(api.app):
            async def ask(index, limit=256):
                request = api.GenerateRequest(prompt="JSON only. Use short values. Candidate: Python engineer. "
                    "Job: Python API engineer. " + ["Extract a resume.", "Score fit 0-5.", "Explain the fit."][index],
                    max_tokens=limit, enable_thinking=False, response_schema=schemas[index])
                return await api.generate(request, Connection())

            short = await ask(1, 2)
            assert short["finish_reason"] == "length"
            results = await asyncio.gather(ask(0), ask(1), ask(2))
            for schema, result in zip(schemas, results):
                assert result["finish_reason"] == "stop", result["finish_reason"]
                assert set(json.loads(result["response"])) == set(schema["required"])
            print("Verified truncation and constrained résumé, scoring and explanation generation.")

if __name__ == "__main__":
    asyncio.run(main())
