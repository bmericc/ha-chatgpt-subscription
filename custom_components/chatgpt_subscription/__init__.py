"""ChatGPT Subscription integration."""
import logging
import asyncio

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .client import Client
from .memory import Memory
from .const import DOMAIN
from .mcp import MCPError, fingerprint, read_only_permitted
from .mcp_oauth import refresh_server
from .mcp_callback import setup_callback

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.CONVERSATION]


def credential_store(hass, client_id):
    """Store credentials separately from the entry and protect file permissions."""
    # Hash the provider-issued ID to avoid untrusted path components.
    import hashlib
    key = hashlib.sha256(client_id.encode()).hexdigest()
    return Store(hass, 1, f"{DOMAIN}.{key}", private=True, atomic_writes=True)


def mcp_store(hass, entry_id):
    """Separate private storage for endpoint credentials and approved tool schemas."""
    return Store(hass, 1, f"{DOMAIN}.mcp.{entry_id}", private=True, atomic_writes=True)


def entry_memory(hass, entry_id):
    """Keep one memory store and lock per configuration entry."""
    memories = hass.data.setdefault(DOMAIN + ".memory", {})
    if entry_id not in memories:
        memories[entry_id] = Memory(Store(
            hass, 1, f"{DOMAIN}.memory.{entry_id}", private=True, atomic_writes=True))
    return memories[entry_id]


def mcp_lock(hass, entry_id):
    return hass.data.setdefault(DOMAIN + ".mcp_locks", {}).setdefault(entry_id, asyncio.Lock())


async def async_prepare_mcp_server(hass, entry_id, selected, tool):
    """Reload permissions and serialize token rotation immediately before a call."""
    async with mcp_lock(hass, entry_id):
        store = mcp_store(hass, entry_id)
        servers = (await store.async_load() or {}).get("servers", [])
        server = next((s for s in servers if s["id"] == selected["id"]), None)
        if not server or server["url"] != selected["url"] or not read_only_permitted(server, tool) or not any(
                fingerprint(t) == fingerprint(tool) for t in server.get("tools", [])):
            raise MCPError("MCP permission changed")
        if server["auth"] == "oauth":
            updated = await refresh_server(server)
            if updated is not server:
                await store.async_save({"servers":[updated if s["id"] == server["id"] else s for s in servers]})
                server = updated
        return server


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    setup_callback(hass)
    store = credential_store(hass, entry.data["client_id"])
    credentials = await store.async_load()
    if not credentials:
        raise ConfigEntryAuthFailed("ChatGPT sign-in needed")
    entry.runtime_data = Client(async_get_clientsession(hass), credentials, store.async_save)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass, entry):
    await entry_memory(hass, entry.entry_id).clear()
    hass.data.get(DOMAIN + ".memory", {}).pop(entry.entry_id, None)
    await mcp_store(hass, entry.entry_id).async_remove()
    store = credential_store(hass, entry.data["client_id"])
    credentials = await store.async_load()
    if credentials:
        try:
            client = Client(async_get_clientsession(hass), credentials, store.async_save)
            await client.revoke()
        except Exception:
            _LOGGER.warning("Remote session revocation not confirmed; disconnect this app in ChatGPT Settings")
        finally:
            await store.async_remove()
