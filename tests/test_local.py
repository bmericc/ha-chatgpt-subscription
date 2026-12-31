"""Local routing and isolation from cloud conversation history."""
import importlib
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock
from test_protocol import p

local = importlib.import_module("chatgpt_subscription.local")


class LocalTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_intent_preserves_context_and_result(self):
        for result in (object(), None):
            conversation = NS(async_handle_intents=AsyncMock(return_value=result))
            hass, user_input, chat_log = object(), object(), object()
            self.assertIs(await local.local_response(hass, user_input, chat_log, conversation), result)
            conversation.async_handle_intents.assert_awaited_once_with(hass, user_input, chat_log)

    async def test_intent_error_is_not_retried(self):
        conversation = NS(async_handle_intents=AsyncMock(side_effect=RuntimeError))
        with self.assertRaises(RuntimeError):
            await local.local_response(None, None, None, conversation)
        conversation.async_handle_intents.assert_awaited_once()

    def test_history_omits_local_turn(self):
        items = [
            NS(role="user", content="hello"),
            NS(role="assistant", content="hi", agent_id="cloud"),
            NS(role="user", content="private switch"),
            NS(role="assistant", content="turned on", agent_id="homeassistant"),
            NS(role="user", content="next"),
        ]
        self.assertEqual(local.cloud_history(items, NS(agent_id="cloud", text="next")), [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
            {"role": "user", "content": "next"},
        ])

    def test_history_bounded_to_complete_turns(self):
        items = [item for i in range(30) for item in (
            NS(role="user", content=str(i)),
            NS(role="assistant", content=str(i), agent_id="cloud"))]
        messages = local.cloud_history(items, NS(agent_id="cloud", text="new"))
        self.assertEqual(len(messages), 19)
        self.assertEqual(messages[0]["role"], "user")
        self.assertEqual(messages[-1]["content"], "new")
