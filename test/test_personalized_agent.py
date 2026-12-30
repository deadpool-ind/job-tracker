import unittest
from personalized_agent import read_resume
from pathlib import Path
from tempfile import TemporaryDirectory


import json
import httpx
from unittest.mock import patch
from personalized_agent import PersonalizedJobAgent, rank_jobs, ResumeProfile, extract_resume, ExtractionError
from scoring import validate_assessment, WEIGHTS
from google.adk.runners import InMemoryRunner


def sample_profile():
    return ResumeProfile(skills=["SQL"], experience=["Built ETL"], projects=[],
                         education=[], certifications=[])


def assessment(title, rating):
    return dict(best_matching_role="Python engineer", confidence="high",
                eligibility="UNKNOWN", scores=dict.fromkeys(WEIGHTS, rating))


class RankingTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_ranks_every_job_before_display_limit(self):
        jobs = [dict(title=t, location="Paris", board="test", description="Build pipelines",
                     jobUrl="https://example.org/job", applyUrl="https://example.org/apply")
                for t in ("Python engineer", "Developer", "Data specialist")]
        requests = []
        def respond(request):
            if request.url.path.endswith("/clear-prefix"):
                return httpx.Response(200, json={})
            payload = json.loads(request.content)
            if payload["max_tokens"] == 512:
                self.assertIn("original text", payload["prompt"])
                return httpx.Response(200, json={"response": sample_profile().model_dump_json()})
            self.assertEqual(payload["max_tokens"], 256)
            self.assertNotIn("strengths", payload["prompt"])
            self.assertNotIn("original text", payload["prompt"])
            requests.append(payload["prompt"])
            self.assertEqual(request.url.path, "/generate")
            answer = [json.dumps(assessment("Python engineer", 2)), "bad", "bad",
                      json.dumps(assessment("Data specialist", 5))][len(requests)-1]
            return httpx.Response(200, json={"response": answer})

        client = httpx.AsyncClient(base_url="http://localhost/generate", transport=httpx.MockTransport(respond))
        agent = PersonalizedJobAgent(resume="original text", roles=["Python engineer"],
            locations=["London"], skills=["SQL"], exclude=["intern"], live=False, limit=1)
        runner = InMemoryRunner(agent=agent)
        try:
            with patch("personalized_agent.model_client", return_value=client), patch(
                    "personalized_agent.SNAPSHOT") as snapshot:
                snapshot.read_text.return_value = json.dumps(jobs)
                events = await runner.run_debug("Rank", quiet=True)
        finally:
            await runner.close()
        self.assertEqual(len(requests), 4)
        self.assertEqual(agent.resume, "")
        self.assertEqual(agent.extracted, sample_profile())
        self.assertEqual(agent.unscored, 1)
        self.assertEqual([a.overall_score for a, _ in agent.matches], [100, 40])
        self.assertEqual(agent.matches[0][0].recommendation, "EXCELLENT_MATCH")
        for prompt, job in zip([requests[0], requests[1], requests[3]], jobs):
            for term in ("Built ETL", "London", "SQL", "intern", job["title"], "Build pipelines"):
                self.assertIn(term, prompt)
        output = events[-1].content.parts[0].text
        self.assertIn("2 scored out of 3", output)
        self.assertIn('"overall_score": 100', output)
        self.assertIn("Data specialist", output)
        self.assertNotIn('"overall_score": 40', output)


    async def test_wrapped_profile(self):
        wrapped = "```json\n" + sample_profile().model_dump_json() + "\n```"
        with patch("personalized_agent.generate", return_value=wrapped):
            self.assertEqual(await extract_resume(None, "private"), sample_profile())

    @patch.dict("os.environ", RANKING_MAX_RETRIES="0")
    async def test_timeout_keeps_completed_scores(self):
        jobs = [{"title": "A"}, {"title": "B"}]
        good = json.dumps(assessment("A", 4))
        with patch("personalized_agent.generate", side_effect=[good, httpx.ReadTimeout("timeout")]):
            results = await rank_jobs(jobs, {"roles": ["Python engineer"]}, None)
            self.assertEqual([job["title"] for _, job in results], ["A"])
        with patch("personalized_agent.generate", side_effect=httpx.ReadTimeout("timeout")):
            with self.assertRaises(httpx.ReadTimeout):
                await rank_jobs(jobs, {}, None)

    async def test_invalid_profile(self):
        for response in ("bad", "{}", json.dumps(dict.fromkeys(sample_profile().model_dump(), []))):
            with patch("personalized_agent.generate", return_value=response):
                with self.assertRaises(ExtractionError):
                    await extract_resume(None, "private")

    async def test_server_without_schema(self):
        calls = []
        def respond(request):
            if request.url.path.endswith("/clear-prefix"):
                return httpx.Response(200, json={})
            calls.append(json.loads(request.content))
            return httpx.Response(200, json=assessment("Analyst", 4))

        async with httpx.AsyncClient(base_url="http://localhost/generate",
                transport=httpx.MockTransport(respond)) as client:
            ranked = await rank_jobs([dict(title="Analyst", jobUrl="test")],
                                     {"roles":["Python engineer"]}, client)
        self.assertEqual(len(calls), 1)
        self.assertEqual(ranked[0][0].overall_score, 80)
        self.assertEqual(ranked[0][0].confidence, "low")


class PersonalizationTests(unittest.TestCase):
    def test_schema(self):
        def validate(data):
            return validate_assessment(json.dumps(data), {"title":"A"}, ["Python engineer"])
        for bad in (6, -1, True, "3", 1.5):
            data = assessment("A", 4)
            data["scores"]["education"] = bad
            with self.assertRaises(ValueError):
                validate(data)
        for patch_data in ({"reason":" "}, {"unknown":1}, {"scores":{}},
                           {"best_matching_role":"Unknown"}, {"confidence":"very high"},
                           {"mandatory_requirements":[{"requirement":"Visa","status":"NO"}]}):
            with self.assertRaises(ValueError):
                validate(assessment("A", 4) | patch_data)
        data = assessment("A", None)
        with self.assertRaises(ValueError):
            validate(data)
        data["scores"].update(technical_skills=5, role_alignment=1)
        self.assertEqual(validate(data).overall_score, 70)


    def test_resume(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cv.txt"
            path.write_text("  ")
            with self.assertRaises(ValueError):
                read_resume(path)
            path.write_text("Python")
            self.assertEqual(read_resume(path), "Python")
