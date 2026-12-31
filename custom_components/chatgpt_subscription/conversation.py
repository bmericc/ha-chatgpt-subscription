"""Assist conversation entity; no home-control tools in the initial version."""
import aiohttp
from homeassistant.components import conversation
from homeassistant.const import MATCH_ALL
from homeassistant.helpers import intent

from .client import ReauthRequired
from .const import DEFAULT_PROMPT
from .protocol import ProtocolError


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([ChatGPTSubscriptionAgent(entry)])


class ChatGPTSubscriptionAgent(conversation.ConversationEntity):
    _attr_name = "ChatGPT Subscription"
    _attr_should_poll = False

    def __init__(self, entry):
        self.entry = entry
        self._attr_unique_id = entry.entry_id

    @property
    def supported_languages(self):
        return MATCH_ALL

    async def _async_handle_message(self, user_input, chat_log):
        """Use HA's session chat log; never use OpenAI persistent conversation storage."""
        messages = []
        # Only text from the current agent's chat session is sent.
        for item in chat_log.content:
            role = getattr(item, "role", None)
            content = getattr(item, "content", None)
            if role in ("user", "assistant") and isinstance(content, str) and content:
                if role == "assistant" and getattr(item, "agent_id", None) != user_input.agent_id:
                    continue
                messages.append({"role": role, "content": content})
        if not messages or messages[-1]["role"] != "user":
            messages.append({"role": "user", "content": user_input.text})
        # Restrict context to a recent window for predictable voice latency.
        messages = messages[-20:]
        if messages[0]["role"] == "assistant":
            messages.pop(0)
        language = user_input.language or self.hass.config.language
        try:
            answer = await self.entry.runtime_data.respond(
                self.entry.data["model"], messages, DEFAULT_PROMPT)
        except ReauthRequired:
            self.entry.async_start_reauth(self.hass)
            answer = ("ChatGPT bağlantısını yeniden yetkilendirmen gerekiyor."
                      if language.startswith("tr") else "Please reconnect your ChatGPT account.")
        except (ProtocolError, aiohttp.ClientError, TimeoutError, ValueError):
            answer = ("ChatGPT şu anda yanıt veremiyor. Lütfen tekrar dene."
                      if language.startswith("tr") else "ChatGPT is unavailable. Please try again.")
        else:
            chat_log.async_add_assistant_content_without_tools(
                conversation.AssistantContent(agent_id=user_input.agent_id, content=answer))
            return conversation.async_get_result_from_chat_log(user_input, chat_log)
        response = intent.IntentResponse(language=language)
        response.async_set_speech(answer)
        return conversation.ConversationResult(response=response,
            conversation_id=chat_log.conversation_id, continue_conversation=False)
