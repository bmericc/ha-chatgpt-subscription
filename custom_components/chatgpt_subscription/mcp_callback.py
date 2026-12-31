"""One-time, state-bound option-flow OAuth callback."""
import time
from aiohttp import web
from homeassistant.components.http import HomeAssistantView, KEY_HASS

from .mcp_oauth import CALLBACK_PATH, OAUTH_FLOW_TTL

PENDING_KEY = "chatgpt_subscription_mcp_oauth_pending"
VIEW_KEY = "chatgpt_subscription_mcp_oauth_view"


def register_pending(hass, attempt, flow_id):
    pending = hass.data.setdefault(PENDING_KEY, {})
    for state, record in list(pending.items()):
        if record["expires"] <= time.monotonic() or record["flow"] == flow_id:
            del pending[state]
    if len(pending) >= 50:
        raise ValueError("Too many pending OAuth flows")
    pending[attempt["state"]] = {"flow":flow_id,"expires":attempt["created"]+OAUTH_FLOW_TTL}


def setup_callback(hass):
    if not hass.data.get(VIEW_KEY):
        hass.http.register_view(MCPOAuthCallbackView())
        hass.data[VIEW_KEY] = True


class MCPOAuthCallbackView(HomeAssistantView):
    url = CALLBACK_PATH
    name = "api:chatgpt_subscription:mcp_oauth:callback"
    requires_auth = False

    async def get(self, request):
        headers = {"Cache-Control":"no-store", "Referrer-Policy":"no-referrer"}
        query = request.query
        if any(len(query.getall(key, [])) > 1 for key in ("state","code","error","iss")):
            return web.Response(status=400,text="Invalid OAuth callback.",headers=headers)
        state = query.get("state","")
        if len(state) > 256:
            return web.Response(status=400,text="Invalid OAuth callback.",headers=headers)
        hass = request.app[KEY_HASS]
        pending = hass.data.setdefault(PENDING_KEY,{})
        record = pending.pop(state,None)
        if not record:
            return web.Response(status=400,text="OAuth request expired or invalid. Reopen the setup.",headers=headers)
        expired = record["expires"] < time.monotonic()
        code = query.get("code","")
        data = {"state":state,"code":"" if expired else code,"error":bool(query.get("error")) or expired,"iss":query.get("iss")}
        if len(code) > 8192:
            return web.Response(status=400,text="Invalid OAuth callback.",headers=headers)
        try:
            await hass.config_entries.options.async_configure(flow_id=record["flow"],user_input=data)
        except Exception:
            return web.Response(status=400,text="OAuth flow no longer active. Restart setup.",headers=headers)
        return web.Response(content_type="text/html",headers=headers,
            text="<!doctype html><meta charset=utf-8><title>OAuth complete</title>"
                 "<p>Authorization received. Close this window and return to Home Assistant.</p>"
                 "<script>window.close()</script>")
