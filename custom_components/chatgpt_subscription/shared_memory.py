"""Explicit, bounded shared Memory MCP operations; no model-generated writes."""
import re
import uuid

from .memory import explicit_note, recall_request, normalized
from .mcp import MCPError, tool_permitted, execute

# Reject obvious secret/financial/medical notes locally; provider remains authoritative.
_SENSITIVE = re.compile(r"\b(?:parola|sifre|password|token|api key|api anahtar\w*|"
                        r"kredi kart\w*|credit card|iban|tc kimlik|tckn|"
                        r"diagnosis|teshis|hasta kayd\w*)\b")
_NOTE = re.compile(r"\b(?:bunu hatirla|aklinda tut|unutma|hafizana kaydet|"
                   r"remember (?:this|that)|don't forget|keep in mind)\b")
_RECALL = re.compile(r"\b(?:hafiza\w*|memory|favori\w*|en sevdigim|tercihim|"
                     r"oglumun adi|kizimin adi|benim adim|favorite|my name)\b")


def request_kind(text):
    if explicit_note(text):
        return "submit"
    if recall_request(text) or _RECALL.search(normalized(text)):
        return "search"
    return None


def note_content(text):
    # Preserve Turkish accents and original wording; remove only the command marker.
    matches = list(_NOTE.finditer(normalized(text)))
    if not matches:
        return ""
    match = matches[-1]
    if len(normalized(text)) != len(text):
        # Unicode decomposition can alter offsets. Store the bounded original
        # utterance as a note rather than slicing at incorrect offsets.
        return text.strip() if len(normalized(text).strip()) > len(match.group()) else ""
    return (text[:match.start()] + " " + text[match.end():]).strip(" ,.!?:;\t\n")


def select_memory(servers, name):
    choices = [s for s in servers if s.get("memory_provider") and any(
        t.get("name") == name and tool_permitted(s, t) for t in s.get("tools", []))]
    if len(choices) != 1:
        raise MCPError("No unique approved shared memory tool")
    server = choices[0]
    tool = next(t for t in server["tools"] if t["name"] == name and tool_permitted(server,t))
    return server, tool


async def shared_memory_action(servers, query, kind, prepare_server, *, run=None):
    """Send only the current explicit note/search; never local history or credentials."""
    run = run or execute
    if kind == "submit":
        content = note_content(query)
        if not content:
            raise MCPError("Say what you want to remember")
        if len(content) > 1600 or _SENSITIVE.search(normalized(content)):
            raise MCPError("Sensitive or oversized memory note")
        server, tool = select_memory(servers, "memory_submit")
        args = {"category": "note", "title": content[:120], "content": content,
                "idempotency_key": str(uuid.uuid4())}
    elif kind == "search":
        server, tool = select_memory(servers, "memory_search")
        args = {"query": query[:512], "limit": 5}
    else:
        raise MCPError("Unsupported memory operation")
    server = await prepare_server(server, tool)
    if server.get("auth") != "oauth":
        raise MCPError("Shared Memory requires OAuth")
    scopes = server.get("oauth", {}).get("memory_scopes", [])
    required = "memory:write:voice" if kind == "submit" else "memory:read:voice"
    if required not in scopes:
        raise MCPError("Missing dedicated Memory OAuth scope")
    output = await run(server, tool, args)
    return output[:6000]
