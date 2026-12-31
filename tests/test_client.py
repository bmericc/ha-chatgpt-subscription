"""Mocked network tests of OIDC and token refresh."""
import asyncio
import importlib
import time
import unittest
from unittest.mock import AsyncMock, patch
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt

# Shared import shim from the pure protocol tests.
from test_protocol import c, p
client = importlib.import_module("chatgpt_subscription.client")


class FakeResponse:
    status = 200

    def __init__(self, body):
        self.body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def json(self):
        return self.body


class IdentityTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.jwk = jwt.algorithms.RSAAlgorithm.to_jwk(cls.key.public_key(), as_dict=True)
        cls.jwk["kid"] = "test-signing-key"

    def setup_token(self, **changes):
        claims = {"iss":c.ISSUER, "sub":"account", "aud":"oaiapp_test",
                  "exp":time.time()+600, "nonce":"expected",
                  "email":"test@example.invalid", "email_verified":True}
        claims.update(changes)
        return jwt.encode(claims, self.key, algorithm="RS256",
                          headers={"kid":"test-signing-key"})

    def session(self):
        class Session:
            def get(_, url, **kwargs):
                if url == c.DISCOVERY:
                    return FakeResponse({"issuer":c.ISSUER,"jwks_uri":c.ISSUER+"/jwks"})
                return FakeResponse({"keys":[self.jwk]})
        return Session()

    async def test_valid_signature(self):
        result = await client.validate_identity(self.session(), {"id_token":self.setup_token()},
                                                "oaiapp_test","expected")
        self.assertEqual(result["subject"], "account")

    async def test_wrong_audience(self):
        with self.assertRaises(p.ProtocolError):
            await client.validate_identity(self.session(), {"id_token":self.setup_token(aud="other")},
                                           "oaiapp_test","expected")

    async def test_wrong_nonce(self):
        with self.assertRaises(p.ProtocolError):
            await client.validate_identity(self.session(), {"id_token":self.setup_token(nonce="wrong")},
                                           "oaiapp_test","expected")

    async def test_wrong_signature(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        data = jwt.decode(self.setup_token(), options={"verify_signature":False})
        token = jwt.encode(data,key,algorithm="RS256",headers={"kid":"test-signing-key"})
        with self.assertRaises(p.ProtocolError):
            await client.validate_identity(self.session(), {"id_token":token}, "oaiapp_test","expected")


class RefreshTests(unittest.IsolatedAsyncioTestCase):
    def credentials(self):
        return {"client_id":"oaiapp_test","access_token":"old",
                "refresh_token":"old-refresh","expires_at":0,
                "scopes":c.SCOPES.split()}

    async def test_concurrent_refresh_once(self):
        save = AsyncMock()
        instance = client.Client(None, self.credentials(), save)
        response = {"access_token":"new","refresh_token":"new-refresh","expires_in":3600}
        with patch.object(client,"exchange",new=AsyncMock(return_value=response)) as exchange:
            tokens=await asyncio.gather(*(instance.access_token() for _ in range(5)))
            self.assertEqual(tokens, ["new"]*5)
            exchange.assert_awaited_once()
            save.assert_awaited_once()
            self.assertEqual(instance.credentials["refresh_token"], "new-refresh")

    async def test_save_failure_retains_rotation(self):
        save = AsyncMock(side_effect=[OSError("disk"), None])
        instance = client.Client(None, self.credentials(), save)
        response = {"access_token":"new","refresh_token":"new-refresh","expires_in":3600}
        with patch.object(client,"exchange",new=AsyncMock(return_value=response)) as exchange:
            with self.assertRaises(OSError):
                await instance.access_token()
            self.assertEqual(await instance.access_token(),"new")
            exchange.assert_awaited_once()
            self.assertEqual(save.await_count,2)
