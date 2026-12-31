"""Offline tests for the security and response protocol."""
import base64
import hashlib
import importlib
import json
from pathlib import Path
import sys
import types
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit

# Import only the pure module without executing the HA integration initializer.
package = types.ModuleType("chatgpt_subscription")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components" / "chatgpt_subscription")]
sys.modules["chatgpt_subscription"] = package
p = importlib.import_module("chatgpt_subscription.protocol")
c = importlib.import_module("chatgpt_subscription.const")


class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.attempt = p.Attempt.new()
        self.callback = {"state": self.attempt.state, "client_id": "oaiapp_test", "code": "one-time"}

    def url(self, changes=None):
        return c.REDIRECT + "?" + urlencode({**self.callback, **(changes or {})})

    def test_pkce(self):
        q = parse_qs(urlsplit(self.attempt.url("urn:uuid:test")).query)
        expected = base64.urlsafe_b64encode(hashlib.sha256(self.attempt.verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(q["code_challenge"], [expected])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(q["client_id"], [c.DYNAMIC_CLIENT])
        self.assertEqual(q["redirect_uri"], [c.REDIRECT])
        self.assertEqual(q["nonce"], [self.attempt.nonce])

    def test_callback_exchange(self):
        client, grant = self.attempt.callback(self.url())
        self.assertEqual(client, "oaiapp_test")
        self.assertEqual(grant["code_verifier"], self.attempt.verifier)
        self.assertEqual(grant["resource"], c.RESOURCE)

    def test_reject_wrong_state(self):
        with self.assertRaises(p.ProtocolError):
            self.attempt.callback(self.url({"state":"wrong"}))

    def test_reject_wrong_uri(self):
        with self.assertRaises(p.ProtocolError):
            self.attempt.callback(self.url().replace("127.0.0.1", "localhost"))

    def test_reject_duplicate(self):
        with self.assertRaises(p.ProtocolError):
            self.attempt.callback(self.url() + "&code=another")

    def test_reject_denial(self):
        with self.assertRaises(p.ProtocolError):
            self.attempt.callback(self.url({"error":"access_denied"}))

    def test_reject_missing_client(self):
        with self.assertRaises(p.ProtocolError):
            self.attempt.callback(self.url({"client_id":""}))

    def test_reauth_keeps_client(self):
        attempt = p.Attempt.new("oaiapp_saved")
        url = c.REDIRECT + "?" + urlencode({"state":attempt.state,"code":"x"})
        self.assertEqual(attempt.callback(url)[0], "oaiapp_saved")
        with self.assertRaises(p.ProtocolError):
            attempt.callback(url + "&client_id=oaiapp_other")

    def test_expiration(self):
        from dataclasses import replace
        with self.assertRaises(p.ProtocolError):
            replace(self.attempt, created=self.attempt.created - 601).callback(self.url())

    def test_scope(self):
        payload = {"access_token":"test","refresh_token":"rotate","expires_in":3600,"scope":c.SCOPES}
        record = p.token_record(payload)
        self.assertEqual(record["refresh_token"], "rotate")
        with self.assertRaises(p.ProtocolError):
            p.token_record({**payload,"scope":"openid email"})
        renewed = p.token_record({"access_token":"next","refresh_token":"new","expires_in":3600}, record)
        self.assertEqual(renewed["refresh_token"], "new")


class ResponseTests(unittest.TestCase):
    def test_model_catalog(self):
        self.assertEqual(p.model_catalog({"models":[
            {"slug":"shown","visibility":"list","display_name":"Shown"},
            {"slug":"hidden","visibility":"hidden"}]}), {"shown":"Shown"})

    def test_payload(self):
        payload = p.response_payload("model", [{"role":"user","content":"Hello"}], "Voice answer")
        self.assertEqual(set(payload), {"model","input","instructions","store","stream"})
        self.assertFalse(payload["store"])
        self.assertTrue(payload["stream"])

    def test_search_payload(self):
        payload = p.response_payload("model", [], "Voice", web_search=True)
        self.assertEqual(payload["tools"], [{"type": "web_search"}])
        self.assertEqual(payload["tool_choice"], "auto")
        self.assertEqual(p.response_payload("model", [], "Voice", require_search=True)["tool_choice"],
                         {"type": "web_search"})
        self.assertFalse(payload["store"])
        self.assertTrue(payload["stream"])

    def test_current_query_detection(self):
        for query in ("Bugün Ankara'da hava nasıl?", "Güncel haberler", "Son dakika",
                      "Tomorrow's weather", "What is the latest news?", "Dolar kaç TL?",
                      "İnternetten araştır"):
            with self.subTest(query=query):
                self.assertTrue(p.requires_web_search(query))
        for query in ("Bana masal anlat", "Gökyüzü neden mavi?", "Explain gravity"):
            self.assertFalse(p.requires_web_search(query))

    def test_verified_search(self):
        stream = p.ResponseStream()
        stream.feed('data: {"type":"response.output_text.delta","delta":"Ankara için tahmin."}')
        output = [{"type":"web_search_call","status":"completed"},
                  {"type":"message","content":[{"type":"output_text","annotations":[
                      {"type":"url_citation","url":"https://example.org/forecast","title":"Forecast"}
                  ]}]}]
        stream.feed("data: " + json.dumps({"type":"response.completed","response":{"output":output}}))
        self.assertIn("[example.org](https://example.org/forecast)", stream.result(require_search=True))

    def test_freshness_requires_actual_search(self):
        stream = p.ResponseStream()
        stream.feed('data: {"type":"response.output_text.delta","delta":"I searched the internet."}')
        stream.feed('data: {"type":"response.completed"}')
        with self.assertRaises(p.SearchUnavailable):
            stream.result(require_search=True)

    def test_search_without_citations_is_not_verified(self):
        stream = p.ResponseStream()
        stream.feed('data: {"type":"response.web_search_call.completed"}')
        stream.feed('data: {"type":"response.output_text.delta","delta":"News."}')
        stream.feed('data: {"type":"response.completed"}')
        with self.assertRaises(p.SearchUnavailable):
            stream.result(require_search=True)

    def test_unsafe_citation_ignored(self):
        stream = p.ResponseStream()
        stream.feed('data: {"type":"response.output_text.delta","delta":"News."}')
        output = [{"type":"web_search_call","status":"completed"},
                  {"type":"message","content":[{"type":"output_text","annotations":[
                      {"type":"url_citation","url":"javascript:alert(1)"},
                      {"type":"url_citation","url":"https://user:password@example.org"}
                  ]}]}]
        stream.feed("data: " + json.dumps({"type":"response.completed","response":{"output":output}}))
        with self.assertRaises(p.SearchUnavailable):
            stream.result(require_search=True)

    def test_stream(self):
        stream = p.ResponseStream()
        stream.feed('data: {"type":"response.output_text.delta","delta":"Merhaba "}')
        stream.feed('data: {"type":"response.output_text.delta","delta":"dünya"}')
        stream.feed('data: {"type":"response.completed"}')
        self.assertEqual(stream.result(), "Merhaba dünya")

    def test_truncated(self):
        stream = p.ResponseStream()
        stream.feed('data: {"type":"response.output_text.delta","delta":"Partial"}')
        with self.assertRaises(p.ProtocolError):
            stream.result()

    def test_failed(self):
        with self.assertRaises(p.ProtocolError):
            p.ResponseStream().feed('data: {"type":"response.failed"}')


if __name__ == "__main__":
    unittest.main()
