import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
import sys
from tempfile import TemporaryDirectory
from pathlib import Path

from gemma import GemmaModel, configured
from google.adk.agents import Agent
from google.adk.runners import InMemoryRunner

from collect import collect, load_sources
from sources import check_stopped

SNAPSHOT = Path(__file__).with_name("jobs.json")
SOURCES = Path(__file__).with_name("sources.json")


def search_jobs(query: str, jobs=None) -> dict:
    """Search fresh listings, or the saved snapshot when called without listings."""
    if jobs is None:
        try:
            jobs = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"error": "Cannot read jobs.json. Refresh the snapshot."}

    words = query.casefold().split()
    matches = []
    for job in jobs:
        text = " ".join(str(job.get(k, "")) for k in ("title", "location", "company", "board"))
        if all(word in text.casefold() for word in words):
            matches.append(job)
    return {"total": len(matches), "jobs": matches[:10]}


def save_snapshot(jobs):
    save_json(SNAPSHOT, jobs)


def save_json(path, jobs):
    with TemporaryDirectory(dir=path.parent) as folder:
        temp = Path(folder) / path.name
        temp.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")
        check_stopped()
        temp.replace(path)


def last_fetch():
    """Atomic replacement records completion time, including empty collections."""
    try:
        return datetime.fromtimestamp(SNAPSHOT.stat().st_mtime, timezone.utc)
    except OSError:
        return None


def fetch_jobs(query: str, *, save=True) -> dict:
    """Reuse the whole snapshot for 24 hours, filtering each query separately."""
    stamp = last_fetch()
    if stamp and timedelta(0) <= datetime.now(timezone.utc) - stamp < timedelta(days=1):
        try:
            cached = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
            if isinstance(cached, list) and all(
                isinstance(job, dict) and {"title", "location", "jobUrl", "applyUrl"} <= job.keys()
                for job in cached
            ):
                return dict(search_jobs(query, cached), cached=True, fetched_at=stamp.isoformat())
        except (OSError, ValueError):
            pass

    try:
        boards = load_sources(SOURCES)
    except (OSError, ValueError) as error:
        return {"error": f"Cannot load sources.json: {error}"}
    if not boards:
        return {"error": "No sources configured in sources.json."}
    index = SNAPSHOT.with_suffix(".first_seen.json")
    first_seen = {}
    if save and index.exists():
        try:
            first_seen = json.loads(index.read_text(encoding="utf-8"))
            if not isinstance(first_seen, dict) or not all(
                datetime.fromisoformat(v).tzinfo for v in first_seen.values()
            ):
                raise ValueError()
        except (OSError, TypeError, ValueError):
            return {"error": "Cannot read the undated job discovery index."}
    if save:
        jobs, failed = collect(boards, first_seen=first_seen)
    else:
        jobs, failed = collect(boards)
    if failed and not jobs:
        return {"error": "Some sources failed and no fresh listings were retrieved."}
    result = search_jobs(query, jobs)
    if save:
        save_snapshot(jobs)
        if first_seen:
            save_json(index, first_seen)
        result["saved"] = len(jobs)
        result["fetched_at"] = last_fetch().isoformat()
    if failed:
        result["warning"] = "Some sources failed. Results may be incomplete."
    return result


def create_agent(name="job_agent", instruction=None):
    if not configured():
        return None
    return Agent(
        name=name,
        model=GemmaModel(model=os.getenv("MODEL_NAME", "Qwen/Qwen3.5-4B")),
        instruction=instruction or (
            "Extract only job title, company and location keywords from the request. "
            "Return one space-separated line using only words from the request. "
            "Ignore dates and generic words like jobs. For all listings return ALL. "
            "Example: Find analyst jobs in Berlin -> analyst Berlin"
        ),
    )


async def keywords(question, runner=None, session="debug_session_id"):
    owned = runner is None
    if owned:
        agent = create_agent()
        runner = InMemoryRunner(agent=agent) if agent else None
    if runner and question:
        try:
            events = await runner.run_debug(question, quiet=True, session_id=session)
            answer = events[-1].content.parts[0].text.strip()
            if answer.upper() == "ALL":
                return ""
            if answer and set(answer.lower().split()) <= set(question.lower().split()):
                return answer
        except Exception as error:
            print(f"Model unavailable ({type(error).__name__}).", file=sys.stderr)
        finally:
            if owned:
                await runner.close()
    # Keep basic searches usable without a configured model.
    ignore = set("show list fetch find get me please the all latest new recent available job jobs listings openings roles positions in for from last 24 hours today".split())
    return " ".join(w for w in question.split() if w.lower() not in ignore)


def display(result, source="the last 24 hours"):
    if "error" in result:
        print(result["error"], file=sys.stderr)
        return 1
    if "warning" in result:
        print(result["warning"], file=sys.stderr)
    if result.get("cached"):
        source = "saved jobs.json"
        print(f"Using saved jobs. Last fetched {result['fetched_at']}.")
    if "saved" in result:
        print(f"Saved {result['saved']} listings to jobs.json.")
    print(f"Showing {len(result['jobs'])} of {result['total']} matches from {source}.")
    for i, job in enumerate(result["jobs"], 1):
        company = job.get("company") or job["board"]
        print(f"\n{i}. {job['title']} | {company} | {job['location']}")
        print(job["jobUrl"])
        if job["applyUrl"] != job["jobUrl"]:
            print("Apply:", job["applyUrl"])
    return 0


if __name__ == "__main__":
    question = " ".join(sys.argv[1:]) or input("Search jobs (Enter for all): ")
    query = asyncio.run(keywords(question.strip()))
    print(f"Checking jobs for {query or 'all listings'}...", flush=True)
    raise SystemExit(display(fetch_jobs(query)))
