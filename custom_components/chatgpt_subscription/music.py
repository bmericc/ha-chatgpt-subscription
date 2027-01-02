"""Deterministic, local Music Assistant commands (no LLM service execution)."""
from dataclasses import dataclass
import re
import unicodedata


@dataclass(frozen=True)
class MusicCommand:
    action: str
    name: str = ""
    media_type: str = ""
    target: str = ""
    volume: float = 0


def norm(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().replace("i\u0307", "i").replace("ı", "i").split())


def parse(text):
    """Allow explicit commands only; never interpret arbitrary URLs or service names."""
    text = text.strip().replace("’", "'").rstrip(".!")
    if len(text) > 250 or any(ch in text for ch in "?\n\r:/\\"):
        return None
    target = ""
    prefix = re.fullmatch(r"(.+?)\s+(?:üzerinde|üstünde|on)\s+(.+)", text, re.I)
    if prefix:
        target, text = prefix.groups()
    lowered = norm(text)
    if lowered in {"müziği durdur", "radyoyu durdur", "stop music", "stop radio"}:
        return MusicCommand("media_stop", target=target)
    if lowered in {"müziği duraklat", "pause music"}:
        return MusicCommand("media_pause", target=target)
    if lowered in {"müziğe devam et", "resume music"}:
        return MusicCommand("media_play", target=target)
    volume = re.fullmatch(r"(?:müzik sesini(?: yüzde)?|music volume(?: to)?)\s+(\d{1,3})(?:\s*(?:yap|ayarla|%))?", lowered)
    if volume and int(volume[1]) <= 100:
        return MusicCommand("volume_set", target=target, volume=int(volume[1])/100)
    match = re.fullmatch(r"(radyo\s+.+?|radio\s+.+?|şarkı\s+.+?|sanatçı\s+.+?|çalma listesi\s+.+?|track\s+.+?|artist\s+.+?|playlist\s+.+?)\s+(?:aç|çal|oynat|başlat)", text, re.I)
    if not match:
        match = re.fullmatch(r"play\s+(radio\s+.+?|track\s+.+?|artist\s+.+?|playlist\s+.+?)", text, re.I)
    if not match:
        return None
    name = re.sub(r"'(?:y?[ıiuü]|n[ıiuü])$", "", match[1], flags=re.I)
    media_type = "radio" if norm(name).startswith(("radyo ", "radio ")) else next(
        kind for prefix_, kind in (("şarki ", "track"), ("sanatçi ", "artist"),
                                   ("çalma listesi ", "playlist"), ("track ", "track"),
                                   ("artist ", "artist"), ("playlist ", "playlist"))
        if norm(name).startswith(prefix_))
    if media_type != "radio":
        name = re.sub(r"^(?:çalma listesi|şarkı|sanatçı|track|artist|playlist)\s+", "", name, flags=re.I)
    if not name.strip() or not all(ch.isalnum() or ch in " '-&.,()" for ch in name):
        return None
    return MusicCommand("play_media", name.strip(), media_type, target)


@dataclass(frozen=True)
class Player:
    entity_id: str
    area_id: str | None
    device_id: str | None
    names: tuple[str, ...]


def choose(players, command, device_id=None, area_id=None):
    """Never pick an arbitrary player when several or when the room is unknown."""
    if command.target:
        matches = [p for p in players if norm(command.target) in {norm(n) for n in p.names}]
    elif device_id or area_id:
        matches = [p for p in players if device_id and p.device_id == device_id]
        if not matches and area_id:
            matches = [p for p in players if p.area_id == area_id]
    else:
        matches = players
    return matches[0] if len(matches) == 1 else None


async def music_response(hass, user_input, command):
    """Call only registered Music Assistant/media-player actions with HA context."""
    from homeassistant.components.homeassistant.exposed_entities import async_should_expose
    from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er, intent

    language = user_input.language or hass.config.language
    tr = language.startswith("tr")
    response = intent.IntentResponse(language=language)

    def error(message_tr, message_en):
        response.async_set_error(intent.IntentResponseErrorCode.FAILED_TO_HANDLE,
                                 message_tr if tr else message_en)
        return response

    if not hass.services.has_service("music_assistant", "play_media"):
        return error("Music Assistant bağlı değil.", "Music Assistant is not available.")
    entities, devices, areas = er.async_get(hass), dr.async_get(hass), ar.async_get(hass)

    def entity_area(entry):
        device = devices.async_get(entry.device_id) if entry.device_id else None
        return entry.area_id or (device.area_id if device else None)

    context = user_input.context
    user = await hass.auth.async_get_user(context.user_id) if context.user_id else None
    if context.user_id and user is None:
        return error("Kullanıcı yetkisi doğrulanamadı.", "Could not verify user permissions.")
    players = []
    for state in hass.states.async_all("media_player"):
        entry = entities.async_get(state.entity_id)
        if (not entry or entry.platform != "music_assistant" or entry.disabled_by
                or state.state in {"unavailable", "unknown"}
                or not async_should_expose(hass, "conversation", state.entity_id)):
            continue
        if user and not user.permissions.check_entity(state.entity_id, "control"):
            continue
        area_id = entity_area(entry)
        area = areas.async_get_area(area_id) if area_id else None
        names = [state.name, state.entity_id, *entry.aliases]
        if area:
            names.extend([area.name, *area.aliases])
        players.append(Player(state.entity_id, area_id, entry.device_id, tuple(names)))

    device_id = getattr(user_input, "device_id", None)
    satellite_id = getattr(user_input, "satellite_id", None)
    satellite = entities.async_get(satellite_id) if satellite_id else None
    if satellite and satellite.device_id:
        device_id = satellite.device_id
    device = devices.async_get(device_id) if device_id else None
    area_id = entity_area(satellite) if satellite else (device.area_id if device else None)
    # A satellite that cannot be resolved is not equivalent to a text console.
    if satellite_id and not satellite and not device_id and not command.target:
        return error("Hoparlörün odası belirlenemedi.", "Could not determine the speaker room.")
    player = choose(players, command, device_id, area_id)
    if not player:
        return error("Tek bir izinli Music Assistant hoparlörü belirleyemedim. Hoparlör adını söyle.",
                     "Could not identify one permitted Music Assistant player. Specify its name.")

    domain = "music_assistant" if command.action == "play_media" else "media_player"
    data = {"entity_id": player.entity_id}
    if command.action == "play_media":
        data.update(media_id=command.name, media_type=command.media_type, enqueue="replace")
    elif command.action == "volume_set":
        data["volume_level"] = command.volume
    if not hass.services.has_service(domain, command.action):
        return error("Bu müzik komutu desteklenmiyor.", "This music action is unavailable.")
    await hass.services.async_call(domain, command.action, data, blocking=True, context=context)
    speech = ("Music Assistant'a oynatma komutunu gönderdim." if tr else "Sent the play command to Music Assistant.") if command.action == "play_media" else ("Müzik komutunu gönderdim." if tr else "Sent the music command.")
    response.async_set_speech(speech)
    return response
