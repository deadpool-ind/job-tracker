"""Single-user loopback web interface for the ADK supervisor."""
import asyncio
from threading import Event
from sources import stop_signal
import logging
from time import perf_counter
from uuid import uuid4
from scout_log import elapsed, event, progress, request_id, timed
import httpx
from contextlib import AsyncExitStack, asynccontextmanager
import json
from pathlib import Path
from dataclasses import dataclass, field

from datetime import datetime, timezone
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field

import job_agent as jobs
import supervisor as sup
from personalized_agent import ExtractionError, choices, read_resume

WEB = Path(__file__).with_name("web")
FIELDS = ("roles", "locations", "skills", "exclude")


@dataclass
class Session:
    stack: AsyncExitStack = field(default_factory=AsyncExitStack)
    task: asyncio.Task | None = None
    task_id: str | None = None
    signal: Event = field(default_factory=Event)
    status: dict = field(default_factory=dict)
    filename: str = ""
    ranked_at: datetime | None = None
    touched: float = field(default_factory=perf_counter)

    def stop(self):
        if not self.task or self.task.done() or self.signal.is_set():
            return False
        self.signal.set()
        return self.task.cancel()

    def __post_init__(self):
        try:
            self.agent = sup.Supervisor(self.stack)
        except ValueError:
            self.agent = None


@asynccontextmanager
async def lifespan(app):
    app.state.sessions = {}
    app.state.lock = asyncio.Lock()
    event("server.ready")
    try:
        yield
    finally:
        for session in app.state.sessions.values():
            await session.stack.aclose()
        app.state.sessions.clear()
        event("server.shutdown")


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.middleware("http")
async def local_only(request, call_next):
    from fastapi.responses import Response
    if request.url.path.startswith("/api/") and request.headers.get("X-Scout") != "1":
        return Response(status_code=403)
    if request.url.path in {"/api/chat", "/api/profile", "/api/state", "/api/end", "/api/stop"}:
        key = request.headers.get("X-Session", "")
        if not key or len(key) > 64:
            return Response(status_code=400)
        sessions = app.state.sessions
        if request.url.path == "/api/end":
            if key in sessions:
                sessions[key].stop()
            async with app.state.lock:
                old = sessions.pop(key, None)
                if old:
                    await old.stack.aclose()
            return Response(status_code=204)
        if not app.state.lock.locked():
            for stale, old in list(sessions.items()):
                if perf_counter() - old.touched > 3600:
                    sessions.pop(stale)
                    await old.stack.aclose()
        if key not in sessions:
            sessions[key] = Session()
        request.state.session = sessions[key]
        sessions[key].touched = perf_counter()
        identifier = uuid4().hex
        token = request_id.set(identifier)
        started = perf_counter()
        endpoint = request.url.path
        try:
            event("request.start", endpoint=endpoint)
            response = await call_next(request)
            ms = elapsed(started)
            response.headers["X-Request-ID"] = identifier
            response.headers["Server-Timing"] = f"backend;dur={ms}"
            event("request.complete", logging.WARNING if response.status_code >= 400 else logging.INFO,
                  endpoint=endpoint, status=response.status_code, duration_ms=ms)
        except Exception as exc:
            event("request.failed", logging.ERROR, endpoint=endpoint,
                  error=type(exc).__name__, duration_ms=elapsed(started))
            raise
        finally:
            request_id.reset(token)
    else:
        response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
    return response


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


def read(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def compact(job):
    return {key: job.get(key) for key in ("title", "company", "board", "location", "jobUrl", "applyUrl", "publishedAt", "firstSeenAt", "freshnessBasis")}


@app.get("/api/state")
async def state(request: Request):
    session = request.state.session
    agent = session.agent.personalizer if session.agent else None
    matches = [dict(**compact(job), rank=i, assessment=a.model_dump())
               for i, (a, job) in enumerate(agent.matches, 1)] if agent else []
    return dict(fetched_at=jobs.last_fetch(), jobs=matches, ranked_at=session.ranked_at,
                unscored=agent.unscored if agent else 0,
                profile={k: getattr(agent, k, []) for k in FIELDS}, resume=session.filename)


@app.post("/api/profile")
async def save_profile(request: Request):
    session = request.state.session
    if not session.agent:
        raise HTTPException(503, "Configure the local model before adding a profile.")
    if app.state.lock.locked():
        raise HTTPException(409, "Wait for the current request to finish.")
    agent = session.agent.personalizer
    async with app.state.lock, request.form() as form:
        upload = form.get("resume")
        if upload and upload.filename:
            path = Path(upload.filename)
            if path.suffix.lower() not in {".txt", ".md", ".pdf", ".docx"} or upload.size > 10_000_000:
                raise HTTPException(400, "Choose a PDF, DOCX, TXT or Markdown file under 10 MB.")
            try:
                agent.set_resume(await asyncio.to_thread(read_resume, path, await upload.read()))
            except Exception:
                raise HTTPException(400, "Upload a readable, text-based résumé.")
            session.filename = path.name
        if not agent.has_resume:
            raise HTTPException(400, "Choose a résumé first.")
        for key in FIELDS:
            setattr(agent, key, choices(form.get(key, "")))
        agent.clear_ranking()
        session.ranked_at = None
        return {"ok": True}


class TaskRef(BaseModel):
    task_id: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[a-zA-Z0-9-]{1,64}$")


@app.get("/api/progress")
async def task_progress(request: Request):
    session = app.state.sessions.get(request.headers.get("X-Session"))
    if not session or not session.task_id:
        return {}
    return {"task_id": session.task_id, **session.status}


@app.post("/api/stop")
async def stop(ref: TaskRef, request: Request):
    session = request.state.session
    return {"stopped": session.task_id == ref.task_id and session.stop()}


class Message(TaskRef):
    session: str = Field(pattern=r"^[a-zA-Z0-9-]{1,64}$")
    text: str = Field(min_length=1, max_length=3000)
    detail_rank: int | None = Field(default=None, ge=1)
    ranked_at: datetime | None = None


@app.post("/api/chat")
async def chat(msg: Message, request: Request):
    if app.state.lock.locked():
        raise HTTPException(409, "Another search is running. Please wait.")
    async with app.state.lock:
        session = request.state.session
        session.signal = Event()
        session.task_id = msg.task_id
        token = stop_signal.set(session.signal)
        session.status = {"stage":"routing"}
        status_token = progress.set(session.status)
        session.task = asyncio.create_task(respond(msg, session))
        try:
            return await session.task
        except asyncio.CancelledError:
            if not session.signal.is_set():
                raise
            event("chat.stopped")
            return {"text": "Task stopped.", "stopped": True}
        except (TimeoutError, httpx.TimeoutException):
            event("chat.timeout", logging.ERROR, **session.status)
            raise HTTPException(504, "Qwen timed out. Try restarting with MODEL_BATCH_SIZE=1 and RANKING_WORKERS=1.") from None
        except httpx.HTTPError as exc:
            code = getattr(getattr(exc, "response", None), "status_code", None)
            event("chat.model_failed", logging.ERROR, error=type(exc).__name__, status=code, **session.status)
            reason = f"HTTP {code}" if code else "connection failure"
            raise HTTPException(502, f"Qwen request failed during {session.status['stage']} ({reason}).") from None
        except ExtractionError as exc:
            event("resume.invalid", logging.WARNING)
            raise HTTPException(502, str(exc)) from None
        except HTTPException:
            raise
        except Exception as exc:
            event("chat.failed", logging.ERROR, error=type(exc).__name__)
            raise HTTPException(502, "I couldn't complete that request. Check your Qwen /generate server and try again.")

        finally:
            session.task = session.task_id = None
            progress.reset(status_token)
            stop_signal.reset(token)


async def respond(msg, session):
    agent = session.agent
    rank = msg.detail_rank or sup.detail_rank(msg.text)
    if rank is not None and agent:
        session.status["stage"] = "explaining"
        if msg.detail_rank and (not session.ranked_at or msg.ranked_at != session.ranked_at):
            raise HTTPException(409, "These rankings changed. Reopen Personalized jobs.")
        personalizer = agent.personalizer
        if not 1 <= rank <= len(personalizer.matches):
            return dict(text="Choose a match number from Personalized jobs.", personalized=True)
        try:
            detail = await personalizer.explain(rank)
        except ValueError:
            raise HTTPException(502, "Could not generate details. Try again.") from None
        assessment, job = personalizer.matches[rank - 1]
        return dict(text=f"#{rank} {job['title']} · {assessment.overall_score}/100",
                    explanation=detail.model_dump(), assessment=assessment.model_dump())
    actions = {"Show my saved jobs": "saved", "Fetch the latest jobs": "fetch",
               "Rank jobs for my profile": "personalize"}
    action = actions.get(msg.text)
    with timed("router", shortcut=bool(action)) as metrics:
        if not action and agent:
            action = await agent.route(msg.text, msg.session)
        metrics["intent"] = action if action in ("fetch", "saved", "personalize", "profile") else "help"
    session.status["stage"] = metrics["intent"]
    if action == "fetch":
        with timed("fetch") as metrics:
            result = await asyncio.to_thread(jobs.fetch_jobs, "", save=True)
            metrics.update(cached=result.get("cached", False), count=result.get("total", 0),
                           success="error" not in result, partial="warning" in result)
        if "error" in result:
            return {"text": result["error"]}
        text = "Jobs were already fetched within the last 24 hours." if result.get("cached") else "Jobs have been fetched."
        if not result["total"]:
            text = "No jobs were found in the last fetch."
        return dict(text=(text + " " + result.get("warning", "")).strip())
    if action == "saved":
        return dict(text="You can review your matches in Personalized jobs.", personalized=True)
    if action == "profile":
        return dict(text="Update your résumé and preferences in your profile.", profile=True)
    if action == "personalize":
        listings = read(jobs.SNAPSHOT, [])
        if not listings:
            return dict(text="Fetch jobs first so I have listings to evaluate.")
        if agent and not agent.personalizer.has_resume:
            return dict(text="Add your résumé and preferred roles to start matching.", profile=True, retry=True)
        if agent:
            with timed("personalization", listings=len(listings)):
                await sup.ask(agent.ranking, msg.text, msg.session)
            session.ranked_at = datetime.now(timezone.utc)
            missed = agent.personalizer.unscored
            message = (f"Partial results. {missed} of {len(listings)} jobs were not scored."
                       if missed else "Personalization is complete.")
            return dict(text=message + " Check the Personalized jobs tab.", personalized=True)
    if not agent:
        return dict(text="Set MODEL_URL and API_KEY and restart Scout to enable Qwen chat.")
    return dict(text="I can fetch new jobs, show personalized jobs, or rank them against your résumé.")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8765)
