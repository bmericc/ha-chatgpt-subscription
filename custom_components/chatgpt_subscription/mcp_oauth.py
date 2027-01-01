"""OAuth 2.1 discovery, dynamic registration, PKCE and token renewal for MCP."""
import asyncio
import base64
import hashlib
import hmac
import json
import re
import secrets
import socket
import time
from urllib.parse import urlsplit, urlencode

import aiohttp

from .mcp import MCPError

TIMEOUT = aiohttp.ClientTimeout(total=15)
OAUTH_FLOW_TTL = 1800
MAX_JSON = 128_000
CALLBACK_PATH = "/api/chatgpt_subscription/mcp_oauth/callback"


def https_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise MCPError("Invalid OAuth URL")
    try:
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or url.fragment or any(c.isspace() for c in value)):
            raise ValueError()
        _ = url.port
    except ValueError:
        raise MCPError("OAuth requires valid HTTPS URLs") from None
    return value


def origin(value):
    url = urlsplit(https_url(value))
    return (url.scheme, url.hostname, url.port or 443)


def same_origin(value, base):
    if origin(value) != origin(base):
        raise MCPError("OAuth endpoint origin mismatch")
    return value


def well_known(value, name, *, append=False):
    url = urlsplit(https_url(value))
    path = url.path.rstrip("/")
    return url._replace(path=(path + "/.well-known/" + name if append else
                             "/.well-known/" + name + path), query="", fragment="").geturl()


def challenge_fields(header):
    # RFC 6750 Bearer challenge with quoted or token parameter values.
    if not isinstance(header, str) or len(header) > 8192 or not re.search(r"\bBearer\b", header, re.I):
        return {}
    return {key.lower(): (quoted or bare) for key, quoted, bare in re.findall(
        r'([A-Za-z_]+)\s*=\s*(?:"([^"\\]*)"|([^,\s]+))', header)}


async def read_json(response):
    raw = bytearray()
    async for chunk in response.content.iter_chunked(8192):
        raw.extend(chunk)
        if len(raw) > MAX_JSON:
            raise MCPError("OAuth response too large")
    try:
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError()
        return obj
    except (ValueError, TypeError):
        raise MCPError("OAuth response invalid") from None


def oauth_session():
    return aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), trust_env=False,
                                 connector=aiohttp.TCPConnector(family=socket.AF_INET))


async def get_doc(session, url):
    async with session.get(https_url(url), allow_redirects=False, timeout=TIMEOUT,
                           headers={"Accept":"application/json"}) as response:
        if response.status == 404:
            return None
        if response.status != 200:
            raise MCPError("OAuth discovery request failed")
        return await read_json(response)


async def discover_oauth(endpoint, trusted_issuer=""):
    """Use RFC 9728 and RFC 8414/OIDC. Cross-origin issuer needs explicit approval."""
    endpoint = https_url(endpoint)
    async with oauth_session() as session:
        async with session.post(endpoint, json={"jsonrpc":"2.0","id":1,"method":"initialize",
            "params":{"protocolVersion":"2025-11-25","capabilities":{},
                      "clientInfo":{"name":"ha-chatgpt-subscription","version":"0.5.4"}}},
            headers={"Accept":"application/json, text/event-stream"}, allow_redirects=False,
            timeout=TIMEOUT) as response:
            if response.status != 401:
                raise MCPError("Server did not request OAuth")
            challenge = challenge_fields(response.headers.get("WWW-Authenticate",""))
        locations = ([same_origin(challenge["resource_metadata"], endpoint)]
                     if challenge.get("resource_metadata") else [
                         well_known(endpoint,"oauth-protected-resource"),
                         urlsplit(endpoint)._replace(path="/.well-known/oauth-protected-resource",query="").geturl()])
        protected = None
        for location in dict.fromkeys(locations):
            if (protected := await get_doc(session, location)) is not None:
                break
        if not protected or protected.get("resource") != endpoint:
            raise MCPError("OAuth resource metadata did not match endpoint")
        issuers = protected.get("authorization_servers")
        if not isinstance(issuers, list) or not issuers or len(issuers) > 10:
            raise MCPError("No OAuth authorization server")
        if trusted_issuer:
            if trusted_issuer not in issuers:
                raise MCPError("Trusted OAuth issuer not advertised")
            issuer = https_url(trusted_issuer)
        else:
            issuer = next((i for i in issuers if isinstance(i,str) and
                           origin(i) == origin(endpoint)), None)
            if not issuer:
                raise MCPError("Cross-origin OAuth issuer requires explicit configuration")
        locations = [well_known(issuer,"oauth-authorization-server"),
                     well_known(issuer,"openid-configuration"),
                     well_known(issuer,"openid-configuration",append=True)]
        metadata = None
        for location in dict.fromkeys(locations):
            if (metadata := await get_doc(session,location)) is not None:
                break
        if not metadata or metadata.get("issuer") != issuer:
            raise MCPError("OAuth issuer mismatch")
        if "S256" not in metadata.get("code_challenge_methods_supported", []):
            raise MCPError("OAuth server does not advertise PKCE S256")
        authorization = same_origin(metadata.get("authorization_endpoint"),issuer)
        token = same_origin(metadata.get("token_endpoint"),issuer)
        registration = metadata.get("registration_endpoint")
        if registration:
            registration = same_origin(registration,issuer)
        methods = metadata.get("token_endpoint_auth_methods_supported", ["client_secret_basic"])
        if not isinstance(methods,list):
            raise MCPError("Invalid OAuth token auth metadata")
        scopes = challenge.get("scope")
        if not scopes:
            supported = protected.get("scopes_supported", [])
            if not isinstance(supported, list) or any(not isinstance(s,str) for s in supported):
                raise MCPError("Invalid OAuth scope metadata")
            scopes = " ".join(supported)
        if len(scopes) > 2048 or any(ord(c) < 32 for c in scopes):
            raise MCPError("Invalid OAuth scope")
        return {"issuer":issuer,"resource":endpoint,"authorization_endpoint":authorization,
                "token_endpoint":token,"registration_endpoint":registration,
                "methods":methods,"scope":scopes}


async def register_client(meta, redirect_uri, client_id="", client_secret=""):
    """Public or confidential DCR; optional manually registered credentials."""
    https_url(redirect_uri)
    if client_id:
        if client_secret:
            method = ("client_secret_post" if "client_secret_post" in meta["methods"]
                      else "client_secret_basic")
        else:
            method = "none"
        if method not in meta["methods"]:
            raise MCPError("OAuth client authentication not supported")
        return {"client_id":client_id,"client_secret":client_secret,"method":method}
    endpoint = meta["registration_endpoint"]
    if not endpoint:
        raise MCPError("OAuth server requires a pre-registered client ID")
    method = next((m for m in ("none","client_secret_post","client_secret_basic")
                   if m in meta["methods"]), None)
    if not method:
        raise MCPError("Unsupported OAuth client authentication")
    body = {"client_name":"Home Assistant ChatGPT Subscription MCP",
            "redirect_uris":[redirect_uri],"grant_types":["authorization_code","refresh_token"],
            "response_types":["code"],"token_endpoint_auth_method":method}
    async with oauth_session() as session:
        async with session.post(endpoint,json=body,headers={"Accept":"application/json"},
                allow_redirects=False,timeout=TIMEOUT) as response:
            if response.status not in (200,201):
                raise MCPError("OAuth client registration failed")
            result = await read_json(response)
    cid = result.get("client_id")
    secret = result.get("client_secret","")
    actual = result.get("token_endpoint_auth_method",method)
    if (not isinstance(cid,str) or not cid or len(cid)>4096 or actual not in meta["methods"]
            or actual not in ("none","client_secret_post","client_secret_basic")
            or (actual != "none" and (not isinstance(secret,str) or not secret))
            or (result.get("redirect_uris") is not None and redirect_uri not in result["redirect_uris"])):
        raise MCPError("Invalid OAuth client registration")
    return {"client_id":cid,"client_secret":secret if actual!="none" else "","method":actual}


def new_attempt(meta, client, redirect_uri):
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    code_challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    fields = {"response_type":"code","client_id":client["client_id"],"redirect_uri":redirect_uri,
              "state":state,"code_challenge":code_challenge,"code_challenge_method":"S256",
              "resource":meta["resource"]}
    if meta["scope"]:
        fields["scope"] = meta["scope"]
    authorize = meta["authorization_endpoint"]
    separator = "&" if urlsplit(authorize).query else "?"
    return {"state":state,"verifier":verifier,"created":time.monotonic(),"redirect_uri":redirect_uri,
            "url":authorize+separator+urlencode(fields)}


def valid_callback(attempt, data):
    return (time.monotonic()-attempt["created"] <= OAUTH_FLOW_TTL
            and isinstance(data.get("state"),str)
            and hmac.compare_digest(data["state"],attempt["state"])
            and isinstance(data.get("code"),str) and 0 < len(data["code"]) <= 8192
            and not data.get("error"))


async def token_request(record, data):
    fields = {**data,"resource":record["resource"]}
    method = record["method"]
    auth = None
    if method == "client_secret_basic":
        # OAuth 2.0 form-urlencode the Basic credentials before encoding.
        from urllib.parse import quote_plus
        auth = aiohttp.BasicAuth(quote_plus(record["client_id"]),quote_plus(record["client_secret"]))
    else:
        fields["client_id"] = record["client_id"]
        if method == "client_secret_post":
            fields["client_secret"] = record["client_secret"]
        elif method != "none":
            raise MCPError("Unsupported OAuth token method")
    async with oauth_session() as session:
        async with session.post(same_origin(record["token_endpoint"],record["issuer"]),
                data=fields,auth=auth,headers={"Accept":"application/json"},
                allow_redirects=False,timeout=TIMEOUT) as response:
            if response.status != 200:
                raise MCPError("OAuth token request failed; reconnect server")
            return await read_json(response)


def token_record(payload, old=None):
    old = old or {}
    access = payload.get("access_token")
    refresh = payload.get("refresh_token",old.get("refresh_token",""))
    if (not isinstance(access,str) or not access or len(access)>16384
            or not all(32<ord(c)<127 for c in access)
            or str(payload.get("token_type","")).lower()!="bearer"
            or not isinstance(refresh,str) or len(refresh)>16384):
        raise MCPError("Invalid OAuth token response")
    try:
        lifetime = int(payload.get("expires_in",3600))
        if lifetime <= 0:
            raise ValueError()
    except (ValueError,TypeError,OverflowError):
        raise MCPError("Invalid OAuth expiry") from None
    return {"access_token":access,"refresh_token":refresh,"expires_at":time.time()+lifetime}


async def exchange_code(meta, client, attempt, data):
    if not valid_callback(attempt,data):
        raise MCPError("OAuth callback invalid or expired")
    record = {"issuer":meta["issuer"],"resource":meta["resource"],
              "token_endpoint":meta["token_endpoint"],**client}
    payload = await token_request(record,{"grant_type":"authorization_code",
        "code":data["code"],"redirect_uri":attempt["redirect_uri"],"code_verifier":attempt["verifier"]})
    requested = set(meta.get("scope", "").split())
    if "memory:read:voice" in requested:
        granted = payload.get("scope", meta["scope"])
        if not isinstance(granted, str) or not set(granted.split()) <= requested or "memory:read:voice" not in granted.split():
            raise MCPError("Memory OAuth scope mismatch")
        record["memory_scopes"] = sorted(set(granted.split()))
    return {**record,**token_record(payload)}


async def refresh_server(server):
    record = server["oauth"]
    if record["expires_at"] > time.time()+90:
        return server
    if not record.get("refresh_token"):
        raise MCPError("OAuth grant expired; reconnect server")
    payload = await token_request(record,{"grant_type":"refresh_token","refresh_token":record["refresh_token"]})
    if "memory_scopes" in record and "scope" in payload:
        granted = payload["scope"]
        if not isinstance(granted, str) or not set(granted.split()) <= set(record["memory_scopes"]):
            raise MCPError("Memory OAuth refresh scope mismatch")
    newer = {**record,**token_record(payload,record)}
    if "memory_scopes" in record and "scope" in payload:
        newer["memory_scopes"] = sorted(set(payload["scope"].split()))
    return {**server,"secret":newer["access_token"],"oauth":newer}
