import json
import os
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from agent.billing import Profile
from agent.intent import parse
from agent.main import app


def events(response):
    return [json.loads(l[6:]) for l in response.text.splitlines() if l.startswith("data: ")]


class Boundaries(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"STAND_URL":"https://stand.invalid", "STAND_MODE":"live",
                                          "LLM_BASE_URL":"https://model.invalid/v1", "LLM_API_KEY":"fake", "ENABLE_EVAL":"1"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.calls = []
        self.model = {"choices": [{"message": {"content": '{"i":"balance","s":null,"v":0}'}}]}
        self.owner = 9000000008
        self.auth = {"Authorization": "Bearer test-token-never-a-real-token", "X-Evaluation": "1"}

        def stub(request):
            self.calls.append((request.method, request.url.host, request.url.path))
            if request.url.host == "model.invalid":
                # Stand auth and balance must not leak into the model request.
                self.assertNotIn(self.auth["Authorization"], request.content.decode())
                self.assertNotIn("7701.52", request.content.decode())
                self.assertNotIn("6003.89", request.content.decode())
                return httpx.Response(200, json=self.model)
            if request.url.path == "/profile":
                return httpx.Response(200, json={"owner": {"msisdn": self.owner},
                                                   "billing": {"balance":[{"sum":7701.52}, {"sum":-1697.63}]}})
            raise AssertionError(f"Unexpected path {request.url.path}")

        original = app.state.client
        app.state.client = httpx.AsyncClient(transport=httpx.MockTransport(stub))
        self.addCleanup(setattr, app.state, "client", original)

    def chat(self, text):
        return events(self.client.post("/chat", headers=self.auth, json={"message":text, "history":[]}))

    def test_invalid_model_never_rendered_and_balance_preserved(self):
        self.model = {"choices": [{"message": {"content": "余额 888888, https://example.invalid"}}]}
        result = self.chat("Какой баланс?")
        self.assertEqual(result[0]["type"], "status")
        self.assertEqual(result[-1]["model"], "invalid_output")
        self.assertEqual(result[-1]["intent"], "balance")
        self.assertIn("6 003,89 ₽", json.dumps(result, ensure_ascii=False))
        self.assertNotIn("888888", json.dumps(result, ensure_ascii=False))

    def test_other_number_never_reaches_model_or_answer(self):
        result = self.chat("Какой баланс у +7 (900) 000-00-11?")
        self.assertEqual(result[-1]["route"], "deny")
        self.assertEqual(self.calls, [("GET", "stand.invalid", "/profile")])
        self.assertNotIn("6 003", json.dumps(result, ensure_ascii=False))

    def test_offtopic_no_profile_no_operator(self):
        self.model["choices"][0]["message"]["content"] = '{"i":"offtopic","s":null,"v":1}'
        result = self.chat("Посоветуй фильм")
        self.assertEqual([x["type"] for x in result], ["status", "message", "evaluation"])
        self.assertEqual(self.calls, [("POST", "model.invalid", "/v1/chat/completions")])

    def test_gateway_does_not_forward_forbidden_live_paths_even_with_mock_flag(self):
        with patch.dict(os.environ, {"STAND_MODE":"mock"}):
            for method, path in (("GET", "sms"), ("GET","phone"), ("GET","mock-inbox"),
                                 ("POST","services/check"), ("POST", "services/confirm"),
                                 ("POST", "payment/a/pay"), ("POST","reset")):
                self.assertIn(self.client.request(method, "/stand/"+path, headers=self.auth).status_code, {403,404})
        self.assertEqual(self.calls, [])

    def test_classifier_cannot_add_service_id_or_invent_slot(self):
        self.assertIsNone(parse('{"i":"activate","s":"3 ГБ","v":0,"service_id":1740}', "Подключи 3 ГБ"))
        self.assertIsNone(parse('{"i":"activate","s":"Переадресация","v":0}', "Подключи 3 ГБ"))
        self.assertIsNotNone(parse('{"i":"activate","s":"3 ГБ","v":0}', "Подключи 3 ГБ"))

    def test_incomplete_profile_does_not_become_normal(self):
        self.assertEqual(Profile({"regional_restriction":False,"billing":{}}).diagnosis(), (None,None))


if __name__ == "__main__":
    unittest.main()
