"""Offline tests of the app with a scripted model:  ../venv/bin/python -m unittest"""
import http.client
import json
import threading
import unittest
from unittest import mock

import server as s

SOURCE = "The \U0001F6A2 museum opened in 1998. Entry is free on Fridays."
ANSWER = "The museum \U0001F600 opened in 1989. Entry is free on Fridays."
k = s.kgvs


def model(system, user):
    facts = [("museum", "OPENED_IN", "1989", 0, "opened in 1989"), ("Entry", "FREE_ON", "Fridays", 1, "Entry is free on Fridays")]
    if system == k.GRAPH_PROMPT:
        return json.dumps([{"subject": "museum", "predicate": "OPENED_IN", "object": "1998"},
                           {"subject": "Entry", "predicate": "FREE_ON", "object": "Fridays"}])
    if system == k.EXTRACT_PROMPT:
        return json.dumps([dict(zip(("subject", "predicate", "object", "sentence_id", "quote"), f)) for f in facts])
    if system == k.CANONICALIZE_PROMPT:
        return json.dumps([{**t, "confidence": "HIGH"} for t in json.loads(user)["triples"]])
    if system in (k.VERIFY_PROMPT, k.RECHECK_PROMPT):
        return json.dumps([{"id": i["id"], "explanation": "x", "verdict": "CONTRADICTED" if "1989" in i["claim"] else "CORRECT",
                            "evidence": "museum opened in 1998" if "1989" in i["claim"] else "Entry is free on Fridays"}
                           for i in json.loads(user)["items"]])
    return ANSWER if system == k.ANSWER_PROMPT else "[]"


def slice16(text, a, b):
    return text.encode("utf-16-le")[2 * a:2 * b].decode("utf-16-le")


class Server(unittest.TestCase):
    def setUp(self):
        self.model = model
        patch = mock.patch.object(s, "model_specs", lambda: {"groq": ("groq", "a/b")})
        patch.start()
        self.addCleanup(patch.stop)
        self.app = s.App(0, lambda name: lambda system, user: self.model(system, user))
        self.port = self.app.server_address[1]
        threading.Thread(target=self.app.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.app.server_close)
        self.addCleanup(self.app.shutdown)

    def send(self, data, method="POST", path="/api/check", **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, json.dumps(data) if data is not None else None,
                  {"Content-Type": "application/json", **headers})
        r = c.getresponse()
        body = r.read().decode()
        c.close()
        return r.status, body

    def check(self, **data):
        status, body = self.send({"source": SOURCE, "answer": ANSWER, "model": "groq", **data})
        return status, [json.loads(line) for line in body.splitlines()]

    def test_check_reports_stages_and_result(self):
        status, events = self.check()
        got = events[-1]["result"]
        self.assertEqual(status, 200)
        self.assertEqual([f["verdict"] for f in got["facts"]], ["CONTRADICTED", "CORRECT"])
        self.assertEqual(slice16(got["answer"], got["facts"][0]["start"], got["facts"][0]["end"]), "opened in 1989")
        self.assertEqual(slice16(SOURCE, *got["facts"][0]["places"][0]), "1998")
        self.assertEqual(slice16(SOURCE, *got["facts"][1]["places"][0]), "Entry is free on Fridays")
        self.assertEqual(got["facts"][0]["graph"], [0])
        self.assertIn("second", got["stages"])
        self.assertEqual([e["graph"] for e in events if "graph" in e][0], got["graph"])

    def test_question_is_answered_first(self):
        _, events = self.check(answer="", question="When did it open?")
        self.assertEqual(events[-1]["result"]["answer"], ANSWER)
        self.assertTrue(any(e.get("stage") == "answer" for e in events))

    def test_input_is_checked(self):
        for data, word in (({"source": " "}, "source"), ({"answer": ""}, "answer"), ({"model": "x"}, "model"),
                           ({"answer": "a" * 5001}, "limit"), ({"source": 5}, "source")):
            status, events = self.check(**data)
            self.assertEqual(status, 400)
            self.assertIn(word, events[0]["error"])

    def test_other_websites_are_refused(self):
        self.assertEqual(self.send({}, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.send(None, "GET", "/", Host="evil.example")[0], 403)
        self.assertEqual(self.send({}, **{"Content-Type": "text/plain"})[0], 403)

    def test_errors_hide_provider_details(self):
        def broken(system, user):
            raise RuntimeError("429 per day limit for org_secret key sk-123")
        self.model = broken
        _, events = self.check()
        self.assertIn("no free requests left today", events[-1]["error"])
        self.assertNotIn("secret", json.dumps(events))
        self.model = model
        self.assertIn("result", self.check()[1][-1])  # the app is free again

    def test_one_check_at_a_time(self):
        with self.app.busy:
            self.assertEqual(self.check()[0], 409)

    def test_records_are_passed_on_as_data(self):
        self.assertEqual(s.as_context('{"a": 1}'), {"a": 1})
        self.assertEqual(s.as_context("plain {text}"), "plain {text}")
        self.assertEqual(s.as_context("1998"), "1998")

    def test_page_and_start(self):
        self.assertIn("<title>", self.send(None, "GET", "/")[1])
        start = json.loads(self.send(None, "GET", "/api/start")[1])
        self.assertEqual(start["models"], [{"id": "groq", "name": "b", "provider": "groq", "speed": "about 1 minute"}])


if __name__ == "__main__":
    unittest.main()
