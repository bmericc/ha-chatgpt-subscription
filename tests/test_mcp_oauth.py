"""OAuth discovery, PKCE, registration, token exchange and rotation tests."""
import base64
import hashlib
import importlib
import time
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock, patch

from test_protocol import p
from test_exa import Response
m = importlib.import_module("chatgpt_subscription.mcp_oauth")
mp = importlib.import_module("chatgpt_subscription.mcp")
BASE="https://mcp.example.invalid"
ENDPOINT=BASE+"/mcp"
REDIRECT="https://ha.example.invalid"+m.CALLBACK_PATH
META={"issuer":BASE+"/","resource":ENDPOINT,"authorization_endpoint":BASE+"/authorize",
      "token_endpoint":BASE+"/token","registration_endpoint":BASE+"/register",
      "methods":["client_secret_post","client_secret_basic"],"scope":"mcp"}
CLIENT={"client_id":"cid","client_secret":"client-secret","method":"client_secret_post"}


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls=[]
    async def __aenter__(self): return self
    async def __aexit__(self,*_): pass
    def get(self,url,**kwargs):
        self.calls.append(("GET",url,kwargs))
        return self.responses.pop(0)
    def post(self,url,**kwargs):
        self.calls.append(("POST",url,kwargs))
        return self.responses.pop(0)


class OAuthTests(unittest.IsolatedAsyncioTestCase):
    def test_pkce_and_callback(self):
        attempt=m.new_attempt(META,CLIENT,REDIRECT)
        params=parse_qs(urlsplit(attempt["url"]).query)
        expected=base64.urlsafe_b64encode(hashlib.sha256(attempt["verifier"].encode()).digest()).decode().rstrip("=")
        self.assertEqual(params["code_challenge"],[expected])
        self.assertEqual(params["resource"],[ENDPOINT])
        self.assertNotIn("client-secret",attempt["url"])
        self.assertTrue(m.valid_callback(attempt,{"state":attempt["state"],"code":"abc"}))
        self.assertFalse(m.valid_callback(attempt,{"state":"wrong","code":"abc"}))
        self.assertFalse(m.valid_callback({**attempt,"created":time.monotonic()-1801},{"state":attempt["state"],"code":"abc"}))

    def test_endpoint_validation(self):
        self.assertEqual(m.well_known(BASE+"/tenant","oauth-authorization-server"),
                         BASE+"/.well-known/oauth-authorization-server/tenant")
        with self.assertRaises(mp.MCPError):
            m.same_origin("https://evil.invalid/token",BASE)
        with self.assertRaises(mp.MCPError):
            m.https_url("http://example.invalid")
        self.assertEqual(mp.validate_server("Test",ENDPOINT,"oauth")["auth"],"oauth")

    def discovery_responses(self, **changes):
        metadata={"issuer":BASE+"/","authorization_endpoint":BASE+"/authorize",
            "token_endpoint":BASE+"/token","registration_endpoint":BASE+"/register",
            "token_endpoint_auth_methods_supported":META["methods"],
            "code_challenge_methods_supported":["S256"],**changes}
        return [
            Response(status=401,headers={"WWW-Authenticate":f'Bearer resource_metadata="{BASE}/.well-known/oauth-protected-resource/mcp", scope="mcp"'}),
            Response({"resource":ENDPOINT,"authorization_servers":[BASE+"/"],"scopes_supported":["read"]}),
            Response(metadata),
        ]

    async def test_discovery(self):
        session=Session(self.discovery_responses())
        with patch.object(m,"oauth_session",return_value=session):
            result=await m.discover_oauth(ENDPOINT)
        self.assertEqual(result,META)
        self.assertTrue(all(not c[2]["allow_redirects"] for c in session.calls))

    async def test_discovery_rejects_pkce_missing_and_endpoint_mismatch(self):
        for changes in ({"code_challenge_methods_supported":["plain"]},{"token_endpoint":"https://evil.invalid/token"}):
            with patch.object(m,"oauth_session",return_value=Session(self.discovery_responses(**changes))):
                with self.assertRaises(mp.MCPError):
                    await m.discover_oauth(ENDPOINT)

    async def test_dynamic_confidential_registration(self):
        session=Session([Response({"client_id":"cid","client_secret":"client-secret","token_endpoint_auth_method":"client_secret_post","redirect_uris":[REDIRECT]},status=201)])
        with patch.object(m,"oauth_session",return_value=session):
            result=await m.register_client(META,REDIRECT)
        self.assertEqual(result,CLIENT)
        self.assertEqual(session.calls[0][2]["json"]["redirect_uris"],[REDIRECT])

    async def test_code_exchange_and_rotation(self):
        record={"issuer":BASE+"/","resource":ENDPOINT,"token_endpoint":BASE+"/token",**CLIENT}
        payload={"access_token":"token","token_type":"Bearer","refresh_token":"old-refresh","expires_in":3600}
        attempt=m.new_attempt(META,CLIENT,REDIRECT)
        session=Session([Response(payload),Response({**payload,"access_token":"new","refresh_token":"rotated"})])
        with patch.object(m,"oauth_session",return_value=session):
            result=await m.exchange_code(META,CLIENT,attempt,{"state":attempt["state"],"code":"abc"})
            server={"auth":"oauth","secret":"token","oauth":{**result,"expires_at":0}}
            updated=await m.refresh_server(server)
        self.assertEqual(updated["secret"],"new")
        self.assertEqual(updated["oauth"]["refresh_token"],"rotated")
        self.assertEqual(session.calls[0][2]["data"]["code_verifier"],attempt["verifier"])
        self.assertEqual(session.calls[1][2]["data"]["refresh_token"],"old-refresh")
        self.assertEqual(session.calls[1][2]["data"]["resource"],ENDPOINT)

    async def test_expired_no_refresh(self):
        with self.assertRaises(mp.MCPError):
            await m.refresh_server({"oauth":{"expires_at":0}})
