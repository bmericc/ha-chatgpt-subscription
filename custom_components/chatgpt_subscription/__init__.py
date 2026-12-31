"""ChatGPT Subscription integration."""
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .client import Client
from .const import DOMAIN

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


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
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
