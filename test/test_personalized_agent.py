import unittest
from personalized_agent import read_resume
from pathlib import Path
from tempfile import TemporaryDirectory


import json
import httpx
from unittest.mock import patch
from personalized_agent import PersonalizedJobAgent, rank_jobs
from scoring import validate_assessment, WEIGHTS
from google.adk.runners import InMemoryRunner


def assessment(title, rating):
    return dict(job_title=title, best_matching_role="Python engineer",
                overall_score=12, confidence="high", recommendation="POOR_MATCH",
                scores=dict.fromkeys(WEIGHTS, rating), strengths=["Built ETL"],
                skill_gaps=[], mandatory_requirements=[dict(requirement="Visa", status="UNKNOWN")],
                reason="Relevant pipeline experience")


class RankingTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_ranks_every_job_before_display_limit(self):
        jobs = [dict(title=t, location="Paris", board="test", description="Build pipelines",
                     jobUrl="https://example.org/job", applyUrl="https://example.org/apply")
                for t in ("Python engineer", "Developer", "Data specialist")]
        requests = []
        def respond(request):
            payload = json.loads(request.content)
            requests.append(payload["prompt"])
            self.assertEqual(request.url.path, "/generate")
            answer = [json.dumps(assessment("Python engineer", 2)), "bad", "bad",
                      json.dumps(assessment("Data specialist", 5))][len(requests)-1]
            return httpx.Response(200, json={"response": answer})

        client = httpx.AsyncClient(base_url="http://localhost/generate", transport=httpx.MockTransport(respond))
        agent = PersonalizedJobAgent(resume="Built ETL", roles=["Python engineer"],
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


    async def test_server_without_schema(self):
        calls = []
        def respond(request):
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
