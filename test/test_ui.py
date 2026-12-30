import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from fastapi.testclient import TestClient

from test.test_personalized_agent import assessment, sample_profile
from ui import app


class InterfaceTests(TestCase):
    def test_chat(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            snapshot = folder / "jobs.json"
            report = folder / "assessments.json"
            listing = dict(title="Analyst", location="Remote", board="example",
                           jobUrl="https://example.org/job", applyUrl="https://example.org/apply")
            with (patch.dict(os.environ, MODEL_URL="http://localhost", API_KEY="test"),
                  patch("gemma.load_dotenv"), 
                  patch("job_agent.SNAPSHOT", snapshot), patch("personalized_agent.SNAPSHOT", snapshot),
                  patch("job_agent.collect", return_value=([listing], False)),
                  patch("gemma.generate", return_value="personalize"),
                  patch("personalized_agent.extract_resume", return_value=sample_profile()) as extract,
                  patch("personalized_agent.generate", return_value=json.dumps(assessment("Analyst", 4))) as generate,
                  TestClient(app, base_url="http://localhost") as client):
                self.assertEqual(client.get("/api/state").status_code, 403)
                client.headers.update({"X-Scout":"1", "X-Session":"page1"})
                def send(text):
                    response = client.post("/api/chat", json={"session":"test1", "text":text})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertRegex(response.headers["X-Request-ID"], r"^[0-9a-f]{32}$")
                    self.assertRegex(response.headers["Server-Timing"], r"^backend;dur=[0-9.]+$")
                    return response.json()
                self.assertEqual(send("Fetch the latest jobs"), {"text":"Jobs have been fetched."})
                self.assertNotIn("jobs", send("Fetch the latest jobs"))
                self.assertEqual(client.get("/api/state").json()["jobs"], [])
                self.assertTrue(send("Rank them for me")["profile"])
                upload = client.post("/api/profile", data={"roles":"Developer, Python engineer"},
                                     files={"resume":("cv.txt", b"Example ETL experience")})
                self.assertEqual(upload.status_code, 200, upload.text)
                self.assertEqual(client.get("/api/state").json()["profile"]["roles"], ["Developer","Python engineer"])
                reply = send("Rank them for me")
                self.assertNotIn("jobs", reply)
                self.assertTrue(reply["personalized"])
                self.assertIn("Personalized jobs", reply["text"])
                self.assertEqual(extract.await_count, 1)
                self.assertEqual(generate.await_count, 1)
                first = client.get("/api/state").json()
                self.assertNotIn("reason", first["jobs"][0]["assessment"])
                self.assertNotIn("strengths", first["jobs"][0]["assessment"])
                button = dict(session="details", text="View details", detail_rank=1,
                              ranked_at=first["ranked_at"])
                explanation = dict(reason="ETL experience matches", strengths=["SQL"],
                                   skill_gaps=[], mandatory_requirements=[])
                generate.return_value = json.dumps(explanation)
                details = client.post("/api/chat", json=button).json()
                self.assertEqual(details["explanation"], explanation)
                self.assertEqual(details["assessment"]["overall_score"], 80)
                self.assertEqual(generate.await_count, 2)
                self.assertEqual(send("Explain match #1")["explanation"], explanation)
                self.assertEqual(generate.await_count, 2)
                self.assertNotIn("explanation", send("Explain match #2"))
                generate.return_value = json.dumps(assessment("Analyst", 4))
                self.assertEqual(client.post("/api/profile", data={"roles":"Python engineer"}).status_code, 200)
                send("Rank jobs for my profile")
                self.assertEqual(extract.await_count, 1)
                client.post("/api/profile", data={"roles":"Python engineer"},
                            files={"resume":("cv.txt", b"New resume")})
                send("Rank jobs for my profile")
                self.assertEqual(extract.await_count, 2)
                self.assertEqual(extract.await_args.args[1], "New resume")
                self.assertEqual(client.post("/api/chat", json=button).status_code, 409)
                self.assertEqual(generate.await_count, 4)
                generate.return_value = json.dumps(explanation)
                self.assertEqual(send("Why is the first match a fit?")["explanation"], explanation)
                self.assertEqual(generate.await_count, 5)
                snapshot.write_text("[]")
                matches = client.get("/api/state").json()["jobs"]
                self.assertEqual(matches[0]["assessment"]["overall_score"],80)
                self.assertEqual(matches[0]["location"], "Remote")
                self.assertNotIn("jobs", send("Show my saved jobs"))
                self.assertFalse(report.exists())
                self.assertEqual(list(folder.iterdir()), [snapshot])
                other = client.get("/api/state", headers={"X-Session":"page2"}).json()
                self.assertEqual((other["resume"], other["jobs"]), ("", []))
                self.assertEqual(client.post("/api/end").status_code, 204)
                self.assertEqual(client.get("/api/state").json()["resume"], "")

    def test_error_logging(self):
        with (patch("ui.sup.Supervisor", return_value=None),
              patch("ui.respond", side_effect=RuntimeError("sensitive contents")),
              self.assertLogs("scout", level="INFO") as logs,
              TestClient(app, base_url="http://localhost") as client):
            response = client.post("/api/chat", headers={"X-Scout":"1", "X-Session":"page1"},
                                   json={"session":"test","text":"private query"})
            self.assertEqual(response.status_code, 502)
            self.assertIn("backend;dur=", response.headers["Server-Timing"])
            entries = [json.loads(r.message) for r in logs.records]
            trace = [r for r in entries if r["request_id"]==response.headers["X-Request-ID"]]
            self.assertEqual([r["event"] for r in trace], ["request.start","chat.failed","request.complete"])
            self.assertGreaterEqual(trace[-1]["duration_ms"], 0)
            self.assertNotIn("sensitive contents", str(entries))
            self.assertNotIn("private query", str(entries))

    def test_stop_only_current_session_and_task(self):
        import asyncio
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        started = Event()
        cancelled = Event()

        async def work(msg, session):
            if msg.text == "next":
                return {"text": "ready"}
            from scout_log import progress
            progress.get().update(stage="ranking", active=2, total=365, completed=0, failed=0)
            started.set()
            try:
                await asyncio.sleep(5)
            finally:
                cancelled.set()

        with (patch("ui.sup.Supervisor", return_value=None),
              patch("ui.respond", side_effect=work),
              TestClient(app, base_url="http://localhost") as client,
              ThreadPoolExecutor(max_workers=1) as pool):
            client.headers.update({"X-Scout":"1", "X-Session":"page1"})
            body = {"session":"chat", "task_id":"one", "text":"work"}
            future = pool.submit(client.post, "/api/chat", json=body)
            self.assertTrue(started.wait(2))
            self.assertEqual(client.get("/api/progress").json(),
                             dict(stage="ranking", active=2, total=365, completed=0, failed=0, task_id="one"))
            self.assertEqual(client.get("/api/progress", headers={"X-Session":"page2"}).json(), {})
            self.assertFalse(client.post("/api/stop", headers={"X-Session":"page2"},
                                         json={"task_id":"one"}).json()["stopped"])
            self.assertFalse(client.post("/api/stop", json={"task_id":"old"}).json()["stopped"])
            self.assertTrue(client.post("/api/stop", json={"task_id":"one"}).json()["stopped"])
            self.assertTrue(future.result(timeout=2).json()["stopped"])
            self.assertTrue(cancelled.is_set())
            self.assertEqual(client.get("/api/progress").json(), {})
            self.assertEqual(client.post("/api/chat", json=dict(body, text="next")).json()["text"], "ready")

    def test_model_timeout(self):
        with patch("ui.sup.Supervisor", return_value=None), patch("ui.respond", side_effect=TimeoutError):
            with TestClient(app, base_url="http://localhost") as client:
                result = client.post("/api/chat", headers={"X-Scout":"1","X-Session":"test"},
                                     json={"session":"test","text":"rank"})
                self.assertEqual(result.status_code, 504)
                self.assertIn("timed out", result.json()["detail"])
