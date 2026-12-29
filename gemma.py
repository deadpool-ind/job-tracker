"""Shared non-streaming /generate transport for ADK and job scoring."""
import json
import os
from pathlib import Path

import httpx
from scout_log import event, timed
from dotenv import load_dotenv
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types


def configured():
    load_dotenv(Path(__file__).with_name(".env"))
    return bool(os.getenv("MODEL_URL", "").strip() and os.getenv("API_KEY"))


AUTH_HEADER = "X-API-Key"


def model_client():
    if not configured():
        raise ValueError("Set MODEL_URL and API_KEY in .env.")
    url = httpx.URL(os.environ["MODEL_URL"].strip())
    path = url.path.rstrip("/")
    if not path.endswith("/generate"):
        path += "/generate"
    return httpx.AsyncClient(base_url=url.copy_with(path=path),
                             headers={AUTH_HEADER: os.environ["API_KEY"]}, timeout=300)


async def generate(client, prompt, max_tokens=256):
    event("model.generate.start", prompt_chars=len(prompt), max_tokens=max_tokens)
    with timed("model.generate"):
        return await _generate(client, prompt, max_tokens)


async def _generate(client, prompt, max_tokens):
    url = client.base_url
    response = await client.post(url.copy_with(path=url.path.rstrip("/")), json={"prompt": prompt, "max_tokens": max_tokens, "enable_thinking": False})
    response.raise_for_status()
    try:
        data = response.json()
    except ValueError:
        data = response.text
    if isinstance(data, dict):
        if "scores" in data:
            return json.dumps(data)
        for field in ("response", "generated_text", "text", "output", "result"):
            if field in data:
                data = data[field]
                break
        if isinstance(data, dict) and "scores" in data:
            return json.dumps(data)
    if not isinstance(data, str) or not data.strip():
        raise ValueError("Expected generated text from /generate.")
    return data.strip()


class GemmaModel(BaseLlm):
    async def generate_content_async(self, llm_request, stream=False):
        instruction = llm_request.config.system_instruction
        if isinstance(instruction, types.Content):
            instruction = "\n".join(p.text or "" for p in instruction.parts)
        lines = [instruction or ""]
        for turn in llm_request.contents:
            text = "\n".join(p.text or "" for p in turn.parts or [])
            lines.append(f"{turn.role}: {text}")
        lines.append("model:")
        async with model_client() as client:
            answer = await generate(client, "\n".join(lines))
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=answer)]))
