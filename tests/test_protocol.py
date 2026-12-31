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
