"""Official ChatGPT plan route; credentials never leave the HA backend."""
import asyncio
import time
import hmac
import logging

import aiohttp
import jwt

from .const import DISCOVERY, ISSUER, RESOURCE, TOKEN
from .protocol import ProtocolError, SearchUnavailable, ResponseStream, model_catalog, response_payload, token_record


_LOGGER = logging.getLogger(__name__)


class ReauthRequired(ProtocolError):
    """The renewable session has expired or been revoked."""


async def exchange(session, data):
    async with session.post(TOKEN, data=data, allow_redirects=False,
                            timeout=aiohttp.ClientTimeout(total=30)) as resp:
        if resp.status in (400, 401, 403):
            raise ReauthRequired("Authorization requires a fresh sign-in")
        if resp.status != 200:
            raise ProtocolError("OAuth service unavailable")
        return await resp.json()


async def validate_identity(session, payload, client_id, nonce):
    """Verify OIDC signature and identity, not merely decode the claims."""
    async with session.get(DISCOVERY, allow_redirects=False,
                           timeout=aiohttp.ClientTimeout(total=20)) as resp:
        if resp.status != 200:
            raise ProtocolError("OIDC discovery failed")
        discovery = await resp.json()
    jwks_uri = discovery.get("jwks_uri", "")
    if discovery.get("issuer") != ISSUER or not jwks_uri.startswith(ISSUER + "/"):
        raise ProtocolError("Unexpected OIDC issuer")
    async with session.get(jwks_uri, allow_redirects=False,
                           timeout=aiohttp.ClientTimeout(total=20)) as resp:
        if resp.status != 200:
            raise ProtocolError("Unable to verify identity")
        jwks = await resp.json()
    try:
        raw = payload["id_token"]
        header = jwt.get_unverified_header(raw)
        if header.get("alg") != "RS256":
            raise ProtocolError("Unexpected ID token algorithm")
        matches = [key for key in jwks["keys"] if key.get("kid") == header.get("kid")
                   and key.get("kty") == "RSA"]
        if len(matches) != 1:
            raise ProtocolError("Unknown ID token key")
        public_key = jwt.PyJWK.from_dict(matches[0], algorithm="RS256").key
        claims = jwt.decode(raw, public_key, algorithms=["RS256"],
                            audience=client_id, issuer=ISSUER, leeway=30,
                            options={"require": ["sub", "exp", "iss", "aud", "nonce"]})
        if not hmac.compare_digest(str(claims["nonce"]), nonce):
            raise ProtocolError("Invalid ID token nonce")
        if not claims["sub"]:
            raise ProtocolError("Invalid account identity")
        return {"subject": claims["sub"], "issuer": ISSUER,
                "email": claims.get("email", "") if claims.get("email_verified") is True else "",
                "id_token": raw}
    except (jwt.PyJWTError, KeyError, TypeError, ValueError):
        raise ProtocolError("ID token verification failed") from None


class Client:
    """Refresh tokens under a lock and persist rotation before releasing it."""
    def __init__(self, session, credentials, save):
        self.session = session
        self.credentials = credentials
        self.save = save
        self.lock = asyncio.Lock()
        self.dirty = False

    async def access_token(self, rejected=None):
        async with self.lock:
            if self.dirty:
                await self.save(self.credentials)
                self.dirty = False
            c = self.credentials
            current = c["access_token"]
            if c["expires_at"] > time.time() + 90 and current != rejected:
                return current
            payload = await exchange(self.session, {
                "grant_type": "refresh_token", "client_id": c["client_id"],
                "refresh_token": c["refresh_token"], "resource": RESOURCE,
            })
            updated = {**c, **token_record(payload, c)}
            # Retain the originally validated ID token, not an unvalidated replacement.
            self.credentials = updated
            self.dirty = True
            await self.save(updated)
            self.dirty = False
            return updated["access_token"]

    async def models(self):
        token = await self.access_token()
        for attempt in range(2):
            async with self.session.get(RESOURCE + "/models",
                    headers={"Authorization": "Bearer " + token},
                    allow_redirects=False, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status == 200:
                    return model_catalog(await resp.json())
                if resp.status != 401 or attempt:
                    raise ProtocolError("Model catalog unavailable")
            token = await self.access_token(rejected=token)
        raise ProtocolError("Model catalog unavailable")

    async def respond(self, model, messages, instructions, *, web_search=False, require_search=False):
        stream = await self.respond_stream(model, messages, instructions, web_search=web_search, require_search=require_search)
        return stream.result(require_search=require_search)

    async def respond_stream(self, model, messages, instructions, *, web_search=False,
                             require_search=False, tools=None, tool_choice="auto"):
        token = await self.access_token()
        for attempt in range(2):
            async with self.session.post(RESOURCE + "/responses",
                    json=response_payload(model, messages, instructions,
                                          web_search=web_search, require_search=require_search, tools=tools, tool_choice=tool_choice),
                    headers={"Authorization": "Bearer " + token, "Accept": "text/event-stream"},
                    allow_redirects=False, timeout=aiohttp.ClientTimeout(total=75)) as resp:
                if resp.status == 200:
                    stream = ResponseStream()
                    async for line in resp.content:
                        stream.feed(line.decode("utf-8"))
                    if not stream.completed:
                        raise ProtocolError("Incomplete model response")
                    if stream.searched:
                        _LOGGER.info("Web search completed; citations=%d", len(stream.sources))
                    return stream
                # Some eligible models/accounts still disallow hosted search.
                # A generic 400/403/422 is deliberately not presented as a
                # permanent entitlement diagnosis; never log response bodies.
                if (web_search or require_search) and resp.status in (400, 403, 422):
                    raise SearchUnavailable("Web search request rejected")
                if resp.status == 429:
                    raise ProtocolError("ChatGPT plan usage limit reached")
                if resp.status != 401 or attempt:
                    raise ProtocolError("ChatGPT request failed")
            token = await self.access_token(rejected=token)
        raise ProtocolError("ChatGPT request failed")

    async def revoke(self):
        """Attempt official revocation; caller handles local cleanup."""
        async with self.lock:
            async with self.session.get(DISCOVERY, allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    raise ProtocolError("Revocation discovery failed")
                doc = await resp.json()
            url = doc.get("revocation_endpoint", "")
            if doc.get("issuer") != ISSUER or not url.startswith(ISSUER + "/"):
                raise ProtocolError("Unexpected revocation endpoint")
            async with self.session.post(url, data={
                    "token": self.credentials["refresh_token"],
                    "token_type_hint": "refresh_token",
                    "client_id": self.credentials["client_id"],
                }, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    raise ProtocolError("Remote revocation not confirmed")
