import json
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from contextlib import AsyncExitStack


async def fake_model(self, llm_request, **kwargs):
    request = llm_request.contents[-1].parts[0].text
    label = "fetch" if request == "fetch the jobs" else "personalize"
    yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=label)]))

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import job_agent
import supervisor
from test.test_personalized_agent import sample_profile


@patch("gemma.load_dotenv", lambda path: None)
@patch.dict("os.environ", MODEL_URL="http://localhost:1111", API_KEY="dummy")
@patch("job_agent.GemmaModel.generate_content_async", fake_model)
class SupervisorTests(IsolatedAsyncioTestCase):
    async def test_two_turns(self):
        with TemporaryDirectory() as folder:
            snapshot = Path(folder) / "jobs.json"
            resume = Path(folder) / "resume.txt"
            resume.write_text("Built APIs")
            jobs = [dict(title=f"Developer {i}", location="Remote", board="Example",
                         jobUrl="https://example.org/job", applyUrl="https://example.org/apply")
                    for i in range(12)]
            answers = ["fetch the jobs", "personalize the jobs", str(resume),
                       "AI Engineer, Backend Developer", "Remote", "Python", "Intern", "again", "exit", "rank again", str(resume), "AI Engineer, Backend Developer", "", "", "", "exit"]
            profile_path = Path(folder) / "profile.json"
            with (patch("job_agent.SNAPSHOT", snapshot),
                  patch("personalized_agent.SNAPSHOT", snapshot),
                  patch("job_agent.keywords", return_value=""),
                  patch("job_agent.collect", return_value=(jobs, False)) as collect,
                  patch("personalized_agent.model_client"),
                  patch("personalized_agent.extract_resume", return_value=sample_profile()) as extract,
                  patch("personalized_agent.rank_jobs", return_value=[]) as rank,
                  patch("builtins.input", side_effect=answers), patch("builtins.print")):
                await supervisor.main()
                self.assertEqual(rank.await_count, 2)
                self.assertEqual(extract.await_count, 1)
                self.assertEqual(rank.await_args.args[1]["recent_requests"],
                                 ["personalize the jobs", "again"])
                self.assertFalse(profile_path.exists())
                await supervisor.main()
            collect.assert_called_once()
            self.assertEqual(json.loads(snapshot.read_text()), jobs)
            self.assertEqual(rank.await_count, 3)
            listings, profile, _ = rank.await_args.args
            self.assertEqual(listings, jobs)
            self.assertEqual(profile["roles"], ["AI Engineer", "Backend Developer"])
            self.assertEqual(extract.await_count, 2)
            self.assertEqual(profile["resume"], sample_profile().model_dump())
            self.assertEqual(profile["recent_requests"], ["rank again"])

    async def test_forget(self):
        async with AsyncExitStack() as stack:
            router = supervisor.Supervisor(stack)
            router.personalizer.extracted = sample_profile()
            await router.handle("/forget")
            self.assertFalse(router.personalizer.has_resume)

    async def test_failed_fetch_preserves_saved_jobs(self):
        with TemporaryDirectory() as folder:
            snapshot = Path(folder) / "jobs.json"
            snapshot.write_text('[{"title":"Previous"}]')
            with patch("job_agent.SNAPSHOT", snapshot), patch("job_agent.collect", return_value=([], True)):
                self.assertIn("error", job_agent.fetch_jobs("", save=True))
            self.assertEqual(json.loads(snapshot.read_text())[0]["title"], "Previous")

    async def test_missing_snapshot(self):
        with patch("job_agent.SNAPSHOT") as snapshot, patch("builtins.input") as prompt, patch("builtins.print"):
            snapshot.read_text.side_effect = FileNotFoundError
            async with AsyncExitStack() as stack:
                router = supervisor.Supervisor(stack)
                await router.handle("rank these jobs")
            prompt.assert_not_called()
