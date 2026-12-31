"""Pure OAuth and streaming protocol helpers (no Home Assistant dependency)."""
import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit

from .const import AUTHORIZE, DYNAMIC_CLIENT, NAME, REDIRECT, RESOURCE, SCOPES, REQUIRED_SCOPES


class ProtocolError(Exception):
    """Safe, externally displayable protocol failure."""


@dataclass(frozen=True)
class Attempt:
    state: str
    nonce: str
    verifier: str
    created: float
    client_id: str

    @classmethod
    def new(cls, client_id=DYNAMIC_CLIENT):
        return cls(secrets.token_urlsafe(32), secrets.token_urlsafe(32),
                   secrets.token_urlsafe(64), monotonic(), client_id)

    def url(self, host_id):
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(self.verifier.encode()).digest()).decode().rstrip("=")
        params = dict(client_id=self.client_id, ext_agent_host_id=host_id,
                      response_type="code", redirect_uri=REDIRECT, scope=SCOPES,
                      resource=RESOURCE, state=self.state, nonce=self.nonce,
                      code_challenge_method="S256", code_challenge=challenge)
        if self.client_id == DYNAMIC_CLIENT:
            params["agent_name_hint"] = NAME
        return AUTHORIZE + "?" + urlencode(params)

    def callback(self, value):
        if monotonic() - self.created > 600:
            raise ProtocolError("Authorization expired")
        parsed = urlsplit(value.strip())
        actual = parsed._replace(query="", fragment="").geturl()
        if actual != REDIRECT or parsed.fragment:
            raise ProtocolError("Invalid callback URI")
        q = parse_qs(parsed.query, keep_blank_values=True)
        if any(len(v) != 1 for v in q.values()):
            raise ProtocolError("Duplicate callback parameters")
        def get(key):
            return q.get(key, [""])[0]
        if not hmac.compare_digest(get("state"), self.state):
            raise ProtocolError("State mismatch")
        if get("error"):
            raise ProtocolError("Authorization declined or failed")
        client = get("client_id") or self.client_id
        if not get("code") or not client or client == DYNAMIC_CLIENT:
            raise ProtocolError("Missing authorization code or issued client")
        if self.client_id != DYNAMIC_CLIENT and client != self.client_id:
            raise ProtocolError("Client mismatch")
        return client, {
            "grant_type": "authorization_code", "client_id": client,
            "code": get("code"), "code_verifier": self.verifier,
            "redirect_uri": REDIRECT, "resource": RESOURCE,
        }


def token_record(payload, previous=None):
    """Require plan scope, a bearer token and renewable session; never log payloads."""
    previous = previous or {}
    scopes = set(payload.get("scope", " ".join(previous.get("scopes", []))).split())
    if not REQUIRED_SCOPES <= scopes:
        raise ProtocolError("ChatGPT plan permission missing")
    if payload.get("token_type", "Bearer").lower() != "bearer":
        raise ProtocolError("Unexpected token type")
    access = payload.get("access_token")
    refresh = payload.get("refresh_token") or previous.get("refresh_token")
    if not access or not refresh:
        raise ProtocolError("Missing tokens")
    lifetime = int(payload.get("expires_in", 0))
    if lifetime <= 0:
        raise ProtocolError("Invalid token expiry")
    import time
    return {"access_token": access, "refresh_token": refresh,
            "expires_at": time.time() + lifetime, "scopes": sorted(scopes)}


def model_catalog(payload):
    """Only models advertised for display by the authorized account."""
    return {m["slug"]: m.get("display_name", m["slug"])
            for m in payload.get("models", [])
            if m.get("visibility") == "list" and m.get("slug")}


def response_payload(model, messages, instructions):
    return {"model": model, "input": messages, "instructions": instructions,
            "store": False, "stream": True}


class ResponseStream:
    """Accumulate SSE text; success requires an explicit completion event."""
    def __init__(self):
        self.parts = []
        self.completed = False

    def feed(self, line):
        if not line.startswith("data:"):
            return
        raw = line[5:].strip()
        if not raw or raw == "[DONE]":
            return
        event = json.loads(raw)
        kind = event.get("type")
        if kind == "response.output_text.delta":
            self.parts.append(event.get("delta", ""))
        elif kind in {"response.failed", "response.incomplete", "error"}:
            raise ProtocolError("Model response failed")
        elif kind == "response.completed":
            self.completed = True

    def result(self):
        answer = "".join(self.parts).strip()
        if not self.completed or not answer:
            raise ProtocolError("Incomplete or empty model response")
        return answer
