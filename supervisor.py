"""Single-user interactive Google ADK supervisor."""
import asyncio
from contextlib import AsyncExitStack
import json
import re
from pathlib import Path

from google.adk.runners import InMemoryRunner

import job_agent
from personalized_agent import PersonalizedJobAgent, choices, read_resume

ROUTING = """Classify the latest message using previous turns to resolve follow-ups.
Reply with exactly one label:
fetch = collect fresh jobs, search for openings, refresh listings
saved = display existing listings without fetching
personalize = rank saved jobs by fit, recommend roles or refine recommendations
profile = change career preferences or resume
help = unrelated, unclear or asking for help
Never answer the question yourself."""


def detail_rank(request):
    """Resolve explicit references to a numbered result in the latest ranking."""
    text = request.casefold()
    if not re.search(r"\b(explain|details?|why|breakdown)\b", text):
        return None
    number = re.search(r"(?:#|\b(?:job|match|rank|result|number|position|explain)\s*#?)\s*(\d+)\b", text)
    if number:
        return int(number[1])
    for word, rank in (("first", 1), ("top", 1), ("best", 1), ("second", 2), ("third", 3)):
        if re.search(rf"\b{word} (?:job|match|result)\b", text):
            return rank
    return None


def profile_data():
    path = input("Résumé path (Enter to cancel): ").strip().strip("\"'")
    if not path:
        return None
    print("Separate preferences with commas. Press Enter to skip.")
    return dict(path=str(Path(path).expanduser().resolve()),
                roles=choices(input("Preferred roles: ")),
                locations=choices(input("Locations: ")),
                skills=choices(input("Skills: ")),
                exclude=choices(input("Roles or levels to exclude: ")))


def load_profile(agent):
    data = profile_data()
    if not data:
        return False
    try:
        resume = read_resume(Path(data["path"]))
    except Exception as error:
        print(f"Cannot read résumé. {error}. Use /profile to change it.")
        return False
    agent.set_resume(resume)
    for field in ("roles", "locations", "skills", "exclude"):
        setattr(agent, field, data[field])
    return True


async def ask(runner, request, session="debug_session_id"):
    events = await runner.run_debug(request, quiet=True, session_id=session)
    return events[-1].content.parts[0].text.strip()


class Supervisor:
    def __init__(self, stack):
        router = job_agent.create_agent("supervisor", ROUTING)
        if router is None:
            raise ValueError("Set MODEL_URL and API_KEY in .env for model routing.")
        self.personalizer = PersonalizedJobAgent(live=False, limit=10)
        self.router = InMemoryRunner(agent=router)
        self.jobs = InMemoryRunner(agent=job_agent.create_agent())
        self.ranking = InMemoryRunner(agent=self.personalizer)
        for runner in (self.router, self.jobs, self.ranking):
            stack.push_async_callback(runner.close)

    async def route(self, request, session="debug_session_id"):
        return (await ask(self.router, request, session)).casefold().strip(" .`")

    async def handle(self, request):
        if request == "/forget":
            self.personalizer.set_resume("")
            for field in ("roles", "locations", "skills", "exclude"):
                setattr(self.personalizer, field, [])
            for runner in (self.router, self.jobs, self.ranking):
                await runner.session_service.delete_session(
                    app_name=runner.app_name, user_id="debug_user_id", session_id="debug_session_id")
            print("Cleared profile and conversation history.")
            return
        rank = detail_rank(request)
        if rank is not None:
            explanation = await self.personalizer.explain(rank)
            print(explanation.model_dump_json(indent=2))
            return
        if request == "/profile":
            action = "profile"
        else:
            action = await self.route(request)
        if action == "fetch":
            query = await job_agent.keywords(request, self.jobs)
            result = await asyncio.to_thread(job_agent.fetch_jobs, query, save=True)
            job_agent.display(result)
        elif action == "saved":
            job_agent.display(job_agent.search_jobs(""), source="saved jobs.json")
        elif action == "profile":
            if load_profile(self.personalizer):
                print("Profile ready for this session.")
        elif action == "personalize":
            try:
                jobs = json.loads(job_agent.SNAPSHOT.read_text(encoding="utf-8"))
            except (FileNotFoundError, ValueError):
                jobs = None
            if not isinstance(jobs, list) or not jobs:
                print("No saved listings. Ask me to fetch jobs first.")
                return
            if not self.personalizer.has_resume and not load_profile(self.personalizer):
                return
            print(await ask(self.ranking, request))
        else:
            print("Try 'fetch jobs', 'show saved jobs' or 'rank jobs for me'.")


async def main():
    print("Fetch or personalize jobs. /profile replaces preferences, /forget clears them, exit quits.")
    async with AsyncExitStack() as stack:
        supervisor = Supervisor(stack)
        while True:
            request = input("\nYou: ").strip()
            if request.casefold() in {"exit", "quit", "bye"}:
                return
            if request:
                try:
                    await supervisor.handle(request)
                except Exception as error:
                    print(f"Request failed ({type(error).__name__}). Check model settings, jobs.json or /profile.")
                    if isinstance(error, (OSError, ValueError)):
                        print(error)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ValueError as error:
        raise SystemExit(str(error))
    except (EOFError, KeyboardInterrupt):
        print()
