"""Shared non-streaming /generate transport for ADK and job scoring."""
import json
from contextlib import asynccontextmanager
from contextvars import ContextVar
from uuid import uuid4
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


_ranking = ContextVar("ranking_prefix", default=None)


@asynccontextmanager
async def ranking_prefix(client, prefix):
    """Share one ephemeral cache namespace across this run's async workers."""
    enabled = os.getenv("PROMPT_CACHE", "1").strip().lower() not in {"0", "false", "off"}
    scope = {"id": uuid4().hex, "prefix": prefix, "sent": False} if enabled else None
    token = _ranking.set(scope)
    try:
        yield
    finally:
        _ranking.reset(token)
        if scope and scope["sent"]:
            url = client.base_url
            path = url.path.rstrip("/") + "/clear-prefix"
            try:
                response = await client.post(url.copy_with(path=path),
                                             json={"scope": scope["id"]}, timeout=3)
                response.raise_for_status()
            except httpx.HTTPError:
                event("prefix.release_failed")


class ModelText(str):
    def __new__(cls, text, finish_reason):
        result = super().__new__(cls, text)
        result.finish_reason = finish_reason
        return result


async def generate(client, prompt, max_tokens=256, *, schema=None):
    event("model.generate.start", prompt_chars=len(prompt), max_tokens=max_tokens)
    with timed("model.generate"):
        return await _generate(client, prompt, max_tokens, schema)


async def _generate(client, prompt, max_tokens, schema):
    url = client.base_url
    payload = {"prompt": prompt, "max_tokens": max_tokens, "enable_thinking": False}
    if schema is not None:
        payload["response_schema"] = schema
    scope = _ranking.get()
    if scope and prompt.startswith(scope["prefix"]):
        payload.update(prefix_scope=scope["id"], prefix_chars=len(scope["prefix"]))
        scope["sent"] = True
    response = await client.post(url.copy_with(path=url.path.rstrip("/")), json=payload)
    response.raise_for_status()
    try:
        data = response.json()
    except ValueError:
        data = response.text
    finish = None
    if isinstance(data, dict):
        if data.get("finish_reason") in ("stop", "length", "cancelled"):
            finish = data["finish_reason"]
            event("model.finish", reason=finish, max_tokens=max_tokens)
        for field in ("response", "generated_text", "text", "output", "result"):
            if field in data:
                data = data[field]
                break
        if isinstance(data, dict):
            data = json.dumps(data)
    if not isinstance(data, str) or (not data.strip() and schema is None):
        raise ValueError("Expected generated text from /generate.")
    return ModelText(data.strip(), finish)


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
