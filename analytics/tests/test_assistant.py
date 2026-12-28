import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from backend import assistant

class Response:
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, n): return json.dumps({"choices":[{"message":{"content":"Read-only diagnosis"}}]}).encode()

class Opener:
    def __init__(self): self.request = None
    def open(self, req, timeout):
        self.request = req
        assert timeout == 20
        return Response()

class AssistantTests(unittest.TestCase):
    def setUp(self):
        assistant._last_call = -1e12

    def test_only_aggregate_fields(self):
        now=datetime.now(timezone.utc)
        context=assistant.aggregate(
            {"hit_bytes":123,"client_ip":"192.0.2.9","path":"/private"},
            [{"service":"Steam","miss_bytes":4,"top_ips":["192.0.2.9"],"host":"private.example"},
             {"service":"unsafe.example","bytes":123}],
            {"current":{"cpu_pct":17,"password":"secret"}}, "1h", now, now)
        text=json.dumps(context)
        self.assertIn("Steam",text)
        self.assertIn("Other",text)
        for forbidden in ("192.0.2.9","private.example","unsafe.example","secret","/private","top_ips"):
            self.assertNotIn(forbidden,text)

    def test_reject_sensitive_prompt(self):
        for question in ("IP 192.0.2.9", "2001:db8::1", "https://example.com/private", "me@example.com", "sk-fakekey"):
            with self.subTest(question=question), self.assertRaises(assistant.AssistantError):
                assistant.validate_question(question)
        self.assertEqual(assistant.validate_question("Why is Steam MISS high?"),"Why is Steam MISS high?")

    def test_disabled_no_external_request(self):
        with patch.dict(os.environ, {"XCACHE_OPENAI_API_KEY":""}):
            opener=Opener()
            with self.assertRaises(assistant.AssistantError):
                assistant.ask("Explain HIT", {}, opener=opener)
            self.assertIsNone(opener.request)

    def test_provider_fixed_and_bounded(self):
        with patch.dict(os.environ, {"XCACHE_OPENAI_API_KEY":"test-not-a-real-key", "XCACHE_OPENAI_MODEL":"gpt-4.1-mini"}):
            opener=Opener()
            result=assistant.ask("Explain HIT", {"http":{"hit_bytes":9}}, opener=opener,clock=lambda:100)
            self.assertEqual(result,"Read-only diagnosis")
            self.assertEqual(opener.request.full_url,"https://api.openai.com/v1/chat/completions")
            payload=json.loads(opener.request.data)
            self.assertFalse(payload["store"])
            self.assertEqual(payload["max_completion_tokens"],600)
            self.assertNotIn("test-not-a-real-key",opener.request.data.decode())
            with self.assertRaises(assistant.AssistantError):
                assistant.ask("Explain MISS", {}, opener=opener,clock=lambda:101)

if __name__ == "__main__":
    unittest.main()
