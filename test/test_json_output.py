import json
import unittest
from unittest.mock import patch

import httpx

from personalized_agent import assess_job, extract_resume, ExtractionError
from scoring import Explanation, parse_object
from test.test_personalized_agent import assessment, sample_profile


class JsonChecks(unittest.IsolatedAsyncioTestCase):
    def test_single_object(self):
        self.assertEqual(parse_object('\ufeff```JSON\n{"a":"}"}\n```'), {"a":"}"})
        for bad in ('{"a":1,"a":2}', '{"a":{"b":1,"b":2}}', '{}{}', '[]', 'Here is {}', '{"x":'):
            with self.assertRaises(ValueError):
                parse_object(bad)
        details = dict(reason="fit", strengths=[], skill_gaps=[], mandatory_requirements=[])
        self.assertEqual(Explanation.from_response('```json\n'+json.dumps(details)+'\n```').reason, "fit")

    async def test_truncation_retry(self):
        calls = []
        def send(request):
            calls.append(json.loads(request.content))
            if len(calls) == 1:
                return httpx.Response(200, json=dict(response='{"skills":', finish_reason="length"))
            return httpx.Response(200, json=dict(response=sample_profile().model_dump(), finish_reason="stop"))

        async with httpx.AsyncClient(base_url="http://local/generate", transport=httpx.MockTransport(send)) as client:
            self.assertEqual(await extract_resume(client, "sensitive"), sample_profile())
        self.assertEqual([c["max_tokens"] for c in calls], [512, 1024])
        self.assertIn("truncated", calls[1]["prompt"])
        self.assertEqual(calls[0]["response_schema"], calls[1]["response_schema"])

    async def test_correction_and_private_logs(self):
        good = assessment("role", 4)
        bad = dict(good, confidence="private")
        with self.assertLogs("scout") as logs, patch("personalized_agent.generate",
                side_effect=[json.dumps(bad), '```json\n'+json.dumps(good)+'\n```']) as call:
            result = await assess_job(1, {"title":"API"}, ("profile", ["Python engineer"]), None)
        self.assertEqual(result.overall_score, 80)
        self.assertIn("confidence", call.await_args.args[1])
        self.assertNotIn("private", str(logs.output))
        self.assertEqual(call.await_args.kwargs["schema"]["properties"]["best_matching_role"]["enum"],
                         ["Python engineer"])

    async def test_unknown_keys_redacted_and_retry_bounded(self):
        bad = sample_profile().model_dump() | {"secret-key":"secret-value"}
        with self.assertLogs("scout") as logs, patch("personalized_agent.generate",
                return_value=json.dumps(bad)) as call:
            with self.assertRaises(ExtractionError):
                await extract_resume(None, "secret-resume")
        self.assertEqual(call.await_count, 2)
        self.assertNotIn("secret", str(logs.output))

    async def test_explanation_truncation_uses_shorter_schema(self):
        from gemma import ModelText
        from personalized_agent import checked_json
        good = dict(reason="Relevant ETL work", strengths=["SQL"], skill_gaps=[], mandatory_requirements=[])
        with patch("personalized_agent.generate", side_effect=[
                ModelText('{"reason":"unfinished', "length"), json.dumps(good)]) as generate:
            result = await checked_json(None, "Explain", Explanation, 768, "explanation")
        first, retry = generate.await_args_list
        self.assertEqual(first.kwargs["schema"]["properties"]["strengths"]["maxItems"], 3)
        self.assertEqual(retry.kwargs["schema"]["properties"]["strengths"]["maxItems"], 1)
        self.assertEqual(retry.kwargs["max_tokens"], 384)
        self.assertEqual(result.reason, good["reason"])
