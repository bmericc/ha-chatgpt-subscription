"""Strict local Assist routing without model-controlled service calls."""

async def local_response(hass, user_input, chat_log, conversation):
    """Use HA's own exact intent matching and exposure checks."""
    return await conversation.async_handle_intents(hass, user_input, chat_log)


def cloud_history(items, user_input):
    """Keep cloud turns only; omit device commands and local answers."""
    messages = []
    pending = None
    for item in items:
        role = getattr(item, "role", None)
        content = getattr(item, "content", None)
        if role == "user":
            pending = content if isinstance(content, str) and content else None
        elif role == "assistant":
            if (pending and isinstance(content, str) and content
                    and getattr(item, "agent_id", None) == user_input.agent_id):
                messages.extend(({"role": "user", "content": pending},
                                 {"role": "assistant", "content": content}))
            pending = None
    messages.append({"role": "user", "content": user_input.text})
    # Retain complete turns and the current user message.
    return messages[-19:]
