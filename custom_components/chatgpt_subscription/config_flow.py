"""Config and reauthentication flows for official plan OAuth."""
import uuid

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.network import get_url, NoURLAvailableError
from homeassistant.helpers.selector import (TextSelector, TextSelectorConfig, TextSelectorType,
    SelectSelector, SelectSelectorConfig, SelectSelectorMode, DeviceSelector, DeviceSelectorConfig)

from . import credential_store, mcp_store, mcp_lock, entry_memory
from .mcp import MCPError, MAX_SERVERS, MAX_TOOLS, validate_server, discover, fingerprint, READ_ONLY_POLICIES, tool_permitted
from .mcp_oauth import (CALLBACK_PATH, https_url, discover_oauth, register_client,
    new_attempt, exchange_code, valid_callback)
from .mcp_callback import register_pending
from .client import Client, exchange, validate_identity
from .const import DOMAIN
from .protocol import Attempt, ProtocolError, token_record


class ChatGPTSubscriptionConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return ChatGPTSubscriptionOptionsFlow()

    async def async_step_user(self, user_input=None):
        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=vol.Schema({}))
        return await self._start()

    async def _start(self, entry=None):
        self._entry = entry
        host_store = Store(self.hass, 1, DOMAIN + ".host", private=True, atomic_writes=True)
        host = await host_store.async_load()
        if not host:
            host = {"host_id": uuid.uuid4().urn}
            await host_store.async_save(host)
        self._host_id = host["host_id"]
        self._attempt = Attempt.new(entry.data["client_id"]) if entry else Attempt.new()
        self._url = self._attempt.url(self._host_id)
        return await self.async_step_callback()

    async def async_step_callback(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                client_id, parameters = self._attempt.callback(user_input["callback_url"])
                session = async_get_clientsession(self.hass)
                payload = await exchange(session, parameters)
                identity = await validate_identity(session, payload, client_id, self._attempt.nonce)
                credentials = {**identity, **token_record(payload), "client_id": client_id,
                               "ext_agent_host_id": self._host_id}
                if self._entry:
                    old = await credential_store(self.hass, client_id).async_load()
                    if old and old["subject"] != credentials["subject"]:
                        raise ProtocolError("Account does not match the existing registration")
                    if self._entry.data.get("subject") != credentials["subject"]:
                        raise ProtocolError("Account does not match the existing registration")
                else:
                    await self.async_set_unique_id(client_id)
                    self._abort_if_unique_id_configured()
                async def no_save(_):
                    pass
                self._client = Client(session, credentials, no_save)
                self._models = await self._client.models()
                if not self._models:
                    raise ProtocolError("No available models")
                return await self.async_step_model()
            except (ProtocolError, aiohttp.ClientError, TimeoutError, ValueError, KeyError):
                # Codes are single-use. Restarting uses a newly generated state and PKCE.
                return self.async_abort(reason="authorization_failed")
        return self.async_show_form(
            step_id="callback", errors=errors,
            data_schema=vol.Schema({vol.Required("callback_url"): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD))}),
            description_placeholders={"authorization_url": self._url},
        )

    async def async_step_model(self, user_input=None):
        errors = {}
        if user_input:
            model = user_input["model"]
            if model not in self._models:
                errors["base"] = "invalid_model"
            else:
                try:
                    # Verify model entitlement with a minimal real inference before saving.
                    await self._client.respond(model, [{"role": "user", "content": "Reply with OK."}],
                                               "Reply with one short word.")
                except (ProtocolError, aiohttp.ClientError, TimeoutError, ValueError):
                    errors["base"] = "cannot_connect"
                else:
                    c = self._client.credentials
                    store = credential_store(self.hass, c["client_id"])
                    await store.async_save(c)
                    data = {"client_id": c["client_id"], "subject": c["subject"],
                            "model": model}
                    if self._entry:
                        return self.async_update_reload_and_abort(self._entry, data_updates=data)
                    return self.async_create_entry(
                        title="ChatGPT Subscription" + (" — " + c["email"] if c["email"] else ""),
                        data=data)
        return self.async_show_form(
            step_id="model", errors=errors,
            data_schema=vol.Schema({vol.Required("model"): vol.In(self._models)}),
        )

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        if user_input is not None:
            return await self._start(self._get_reauth_entry())
        return self.async_show_form(step_id="reauth_confirm", data_schema=vol.Schema({}))


class ChatGPTSubscriptionOptionsFlow(config_entries.OptionsFlowWithReload):
    """Manage voice settings and private MCP connections."""

    async def async_step_init(self, user_input=None):
        self._store = mcp_store(self.hass, self.config_entry.entry_id)
        self._servers = (await self._store.async_load() or {}).get("servers", [])
        return self.async_show_menu(step_id="init", menu_options=[
            "settings", "memory", "mcp_add", "mcp_edit", "mcp_remove"
        ])

    async def async_step_settings(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(data={**self.config_entry.options, **user_input})
        return self.async_show_form(
            step_id="settings",
            data_schema=vol.Schema({
                vol.Required("local_control", default=self.config_entry.options.get(
                    "local_control", True)): bool,
                vol.Required("exa_enabled", default=self.config_entry.options.get(
                    "exa_enabled", False)): bool,
            }),
        )

    async def async_step_memory(self, user_input=None):
        if user_input is not None:
            options = self.config_entry.options
            enabled = user_input["memory_enabled"]
            devices = user_input.get("memory_devices", [])
            # Changing access scope, disabling, or explicitly clearing removes old data.
            if (user_input.get("memory_clear") or not enabled
                    or set(devices) != set(options.get("memory_devices", []))):
                await entry_memory(self.hass, self.config_entry.entry_id).clear()
            return self.async_create_entry(data={**options,
                "memory_enabled": enabled, "memory_devices": devices})
        return self.async_show_form(step_id="memory", data_schema=vol.Schema({
            vol.Required("memory_enabled", default=self.config_entry.options.get(
                "memory_enabled", False)): bool,
            vol.Optional("memory_devices", default=self.config_entry.options.get(
                "memory_devices", [])): DeviceSelector(DeviceSelectorConfig(multiple=True)),
            vol.Required("memory_clear", default=False): bool,
        }))

    async def _finish(self, servers):
        # Preserve credentials rotated by an in-flight request and unrelated edits.
        before = {s["id"]:s for s in self._servers}
        after = {s["id"]:s for s in servers}
        changed = {key for key, value in after.items() if before.get(key) != value}
        removed = before.keys() - after.keys()
        async with mcp_lock(self.hass, self.config_entry.entry_id):
            store = mcp_store(self.hass, self.config_entry.entry_id)
            latest = (await store.async_load() or {}).get("servers", [])
            merged = [s for s in latest if s["id"] not in changed and s["id"] not in removed]
            merged.extend(after[key] for key in after if key in changed)
            if len(merged) > MAX_SERVERS or sum(len(s.get("tools", [])) for s in merged) > MAX_TOOLS:
                return self.async_abort(reason="mcp_limit")
            await store.async_save({"servers":merged})
        return self.async_create_entry(data=dict(self.config_entry.options))

    async def async_step_mcp_add(self, user_input=None):
        if len(self._servers) >= MAX_SERVERS:
            return self.async_abort(reason="mcp_limit")
        self._editing = None
        return await self.async_step_mcp_server(user_input)

    def _server_selector(self):
        return vol.Schema({vol.Required("server"): SelectSelector(SelectSelectorConfig(
            options=[{"value": s["id"], "label": s["name"]} for s in self._servers],
            mode=SelectSelectorMode.DROPDOWN))})

    async def async_step_mcp_edit(self, user_input=None):
        if not self._servers:
            return self.async_abort(reason="mcp_empty")
        if user_input is not None:
            self._editing = next((s for s in self._servers if s["id"] == user_input["server"]), None)
            if self._editing is None:
                return self.async_abort(reason="mcp_empty")
            return await self.async_step_mcp_server()
        return self.async_show_form(step_id="mcp_edit", data_schema=self._server_selector())

    async def async_step_mcp_remove(self, user_input=None):
        if not self._servers:
            return self.async_abort(reason="mcp_empty")
        if user_input is not None:
            return await self._finish([s for s in self._servers if s["id"] != user_input["server"]])
        return self.async_show_form(step_id="mcp_remove", data_schema=self._server_selector())

    async def async_step_mcp_server(self, user_input=None):
        errors = {}
        old = self._editing or {}
        if user_input is not None:
            try:
                secret = user_input.get("secret", "")
                if (not secret and old.get("url") == user_input["url"]
                        and old.get("auth") == user_input["auth"]
                        and old.get("header", "") == (user_input.get("header", "")
                                                     if user_input["auth"] == "api_key" else "")):
                    secret = old.get("secret", "")
                server = validate_server(user_input["name"], user_input["url"],
                    user_input["auth"], secret, user_input.get("header", ""))
                if any(s["name"].casefold() == server["name"].casefold() and
                       s["id"] != old.get("id") for s in self._servers):
                    raise MCPError("Duplicate server name")
                policy = user_input.get("read_only_policy")
                if policy not in READ_ONLY_POLICIES:
                    raise MCPError("Read-only policy is required")
                server.update({"id":old.get("id") or uuid.uuid4().hex,
                              "read_only":user_input.get("read_only", True) is not False,"read_only_policy":policy,
                              "memory_provider":user_input.get("memory_provider", False) is True})
                if server.get("memory_provider") and server["auth"] != "oauth":
                    raise MCPError("Shared Memory requires dedicated OAuth")
                if server["auth"] == "oauth":
                    self._draft = server
                    return await self.async_step_mcp_oauth_config()
                self._discovered = await discover(server)
                if not self._discovered:
                    errors["base"] = "mcp_no_tools"
                else:
                    self._draft = server
                    return await self.async_step_mcp_tools()
            except MCPError:
                errors["base"] = "mcp_connect"
            except (ValueError, TypeError, KeyError):
                errors["base"] = "mcp_connect"
        values = user_input or old
        return self.async_show_form(step_id="mcp_server", errors=errors,
            data_schema=vol.Schema({
                vol.Required("name", default=values.get("name", "")): str,
                vol.Required("url", default=values.get("url", "https://")): str,
                vol.Required("auth", default=values.get("auth", "oauth")): SelectSelector(
                    SelectSelectorConfig(options=["oauth", "none", "bearer", "api_key"],
                                         translation_key="mcp_auth", mode=SelectSelectorMode.DROPDOWN)),
                vol.Required("read_only", default=values.get("read_only", True)): bool,
                vol.Required("memory_provider", default=values.get("memory_provider", False)): bool,
                vol.Required("read_only_policy", default=values.get("read_only_policy","strict")): SelectSelector(
                    SelectSelectorConfig(options=["strict","reviewed"],translation_key="mcp_read_only",
                                         mode=SelectSelectorMode.DROPDOWN)),
                vol.Optional("header", default=values.get("header", "X-API-Key")): str,
                vol.Optional("secret", default=""): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            }))

    async def async_step_mcp_oauth_config(self, user_input=None):
        errors = {}
        try:
            default_redirect = get_url(self.hass, prefer_external=True, require_ssl=True).rstrip("/") + CALLBACK_PATH
        except NoURLAvailableError:
            default_redirect = ""
        if user_input is not None:
            try:
                redirect = https_url(user_input["redirect_uri"])
                from urllib.parse import urlsplit
                parsed = urlsplit(redirect)
                if parsed.path != CALLBACK_PATH or parsed.query:
                    raise MCPError("Invalid Home Assistant callback")
                self._oauth_meta = await discover_oauth(self._draft["url"], user_input.get("trusted_issuer",""))
                # A Memory endpoint must request only the dedicated voice scopes.
                if self._draft.get("memory_provider"):
                    self._oauth_meta = {**self._oauth_meta, "scope":"memory:read:voice" +
                        (" memory:write:voice" if self._draft.get("read_only") is False else "")}
                self._oauth_client = await register_client(self._oauth_meta, redirect,
                    user_input.get("client_id",""), user_input.get("client_secret",""))
                self._oauth_redirect = redirect
                return await self._start_mcp_oauth_attempt()
            except (MCPError, aiohttp.ClientError, TimeoutError, ValueError, TypeError, KeyError):
                errors["base"] = "mcp_oauth_discovery"
        values = user_input or {}
        return self.async_show_form(step_id="mcp_oauth_config",errors=errors,
            data_schema=vol.Schema({
                vol.Required("redirect_uri", default=values.get("redirect_uri",default_redirect)): str,
                vol.Optional("trusted_issuer",default=values.get("trusted_issuer","")): str,
                vol.Optional("client_id",default=values.get("client_id","")): str,
                vol.Optional("client_secret",default=""): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            }))

    async def _start_mcp_oauth_attempt(self):
        self._oauth_attempt = new_attempt(self._oauth_meta, self._oauth_client, self._oauth_redirect)
        register_pending(self.hass,self._oauth_attempt,self.flow_id)
        return await self.async_step_mcp_oauth()

    async def async_step_mcp_oauth_retry(self, user_input=None):
        if user_input is not None:
            try:
                return await self._start_mcp_oauth_attempt()
            except (MCPError, ValueError, KeyError):
                return self.async_abort(reason="mcp_oauth_failed")
        return self.async_show_form(step_id="mcp_oauth_retry", data_schema=vol.Schema({}))

    async def async_step_mcp_oauth(self, user_input=None):
        if user_input is not None:
            self._oauth_callback = user_input
            return self.async_external_step_done(next_step_id="mcp_oauth_finish")
        return self.async_external_step(step_id="mcp_oauth", url=self._oauth_attempt["url"])

    async def async_step_mcp_oauth_finish(self, user_input=None):
        try:
            callback = self._oauth_callback
            if callback.get("iss") and callback["iss"] != self._oauth_meta["issuer"]:
                raise MCPError("OAuth callback issuer mismatch")
            if not valid_callback(self._oauth_attempt, callback):
                return await self.async_step_mcp_oauth_retry()
            record = await exchange_code(self._oauth_meta,self._oauth_client,self._oauth_attempt,callback)
            self._draft["secret"] = record["access_token"]
            self._draft["oauth"] = record
            self._discovered = await discover(self._draft)
            if not self._discovered:
                return self.async_abort(reason="mcp_no_tools_oauth")
            return await self.async_step_mcp_tools()
        except (MCPError, aiohttp.ClientError, TimeoutError, ValueError, TypeError, KeyError):
            return await self.async_step_mcp_oauth_retry()

    async def async_step_mcp_tools(self, user_input=None):
        errors = {}
        old = self._editing or {}
        others = [s for s in self._servers if s["id"] != self._draft["id"]]
        remaining = MAX_TOOLS - sum(len(s.get("tools", [])) for s in others)
        if user_input is not None:
            chosen = user_input.get("tools", [])
            if (not user_input.get("approve_tools") or not chosen or len(chosen) > remaining
                    or not set(chosen) <= self._discovered.keys()
                    or not all(tool_permitted(self._draft,self._discovered[name]) for name in chosen)):
                errors["base"] = "mcp_permissions"
            else:
                self._draft["tools"] = [self._discovered[name] for name in chosen]
                return await self._finish([*others, self._draft])
        default = [t["name"] for t in old.get("tools", [])
                   if t["name"] in self._discovered and
                   fingerprint(t) == fingerprint(self._discovered[t["name"]])]
        return self.async_show_form(step_id="mcp_tools", errors=errors,
            description_placeholders={"count": str(len(self._discovered)), "limit": str(max(0, remaining))},
            data_schema=vol.Schema({
                vol.Required("tools", default=default): SelectSelector(SelectSelectorConfig(
                    options=[{"value": name, "label": name + (" [WRITE]" if t.get("read_only_hint") is False else " [READ]") + " — " + t["description"][:90]}
                             for name, t in sorted(self._discovered.items())],
                    multiple=True, mode=SelectSelectorMode.LIST)),
                vol.Required("approve_tools", default=False): bool,
            }))
