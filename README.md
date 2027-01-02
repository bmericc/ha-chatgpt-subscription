# ChatGPT Subscription for Home Assistant

Experimental independent HACS custom integration for the official Sign in with ChatGPT plan-usage flow. This is not an official Home Assistant or OpenAI integration.

**0.7.1 development preview:** local Music Assistant playback and control for exposed players. **0.7.0:** adds per-connection Read-only settings and controlled shared Memory MCP submission/search with dedicated OAuth scopes. v0.6.0 adds optional persistent local conversation memory. v0.5.4 parses complete Cockpit inventory/fleet JSON, projects every server to minimal safe fields, and reports exact totals without model counting. v0.5.3 routes Turkish server-status voice queries (including Kokpit/Kokpet recognition variants) to the configured Cockpit MCP, and executes approved fleet_health directly for fleet-wide status. v0.5.2 adds mandatory MCP read-only policies, fail-closed legacy settings, 30-minute local OAuth authorization and fresh-link retry. v0.5.1 adds OAuth authorization, dynamic registration, PKCE and refresh for MCP servers. v0.5.0 adds a configurable, client-side multi-server MCP connector. v0.4.0 adds native local Assist intent routing. v0.1.0 was tested with Home Assistant 2026.12.4 and an authenticated ChatGPT plan for Turkish text conversation. v0.2.0 added hosted web search, whose live search tests were unsuccessful on the tested account. v0.3.0 adds optional Exa MCP fallback. Back up before upgrading.

## Features

- A separate `chatgpt_subscription` integration and Assist conversation entity; does not replace `openai_conversation`.
- Official dynamic OAuth client, PKCE S256, state and nonce verification, signed OIDC identity verification.
- Account-specific model catalog and test inference during setup.
- Refresh-token rotation serialized per entry; protected local credential storage. Revocation attempted on removal.
- Text responses suitable for Home Assistant's existing speech-to-text and text-to-speech.
- Conversation context comes from the current Home Assistant chat session by default. Opt-in persistent memory retains up to 40 ordinary turns and 30 explicitly remembered notes per approved device or authenticated text user.
- Turkish and English setup translations.
- Hosted OpenAI Web Search for current news, weather, and other fresh information. Explicit Turkish/English freshness cues require a completed search and source citations; regular chat can use automatic search.
- Optional read-only Exa MCP fallback (disabled by default). No Exa API key is needed for the hosted keyless service within its rate limits.
- Source links are retained in text responses, with short spoken source attribution where possible. The HA speech engine may pronounce links.
- Local strict Assist intent handling for exposed devices, enabled by default and configurable. Recognized commands need no cloud inference; unsupported commands fall through to chat. No model-controlled service calls.

## Installation (development testing only)

Requires Home Assistant 2026.12 or newer (target, not verified minimum). Back up Home Assistant first.

1. In HACS, add `https://github.com/bmericc/ha-chatgpt-subscription` as a custom repository of type Integration, then install it. For manual testing, copy `custom_components/chatgpt_subscription` to your configuration's `custom_components`.
2. Restart Home Assistant and use Settings → Devices & services → Add integration → ChatGPT Subscription.
3. On the same computer where your browser runs (not the HA server), download and inspect [tools/login_helper.py](tools/login_helper.py). Run `python3 login_helper.py`. This uses only Python's standard library.
4. Start "Continue with ChatGPT" in the integration setup. Copy the authorization link into the helper when prompted. The helper opens the official authorization page and listens only on 127.0.0.1:1455. Sign in to the intended account and explicitly allow plan usage.
5. Paste the single-use callback URL shown in your local terminal directly into the Home Assistant form over HTTPS or a trusted local connection. Never share the URL in chats, screenshots, logs or issue reports. The helper does not receive or handle refresh/access tokens.
6. Choose an available model and complete the setup. A short inference request verifies access.
7. Create a separate Assist pipeline using the new ChatGPT Subscription conversation agent, with your existing Turkish STT and TTS. Assign it to a compatible voice satellite or a second assistant on your device. Keep your existing pipeline unchanged.

### Upgrade from earlier versions

Back up, replace only the integration directory with the v0.7.1 release, validate configuration and restart HA. Existing OAuth credentials, conversation agent and Assist profiles are retained; do not remove the existing config entry. No new scope or separately billed API key is required by this implementation.

**Local Home Assistant commands** is enabled by default. Manage entity exposure in Settings → Voice assistants → Expose; native commands use the original Assist context and language. A recognized local response (including errors) is returned unchanged. Local commands and responses are excluded from subsequent cloud chat history. Unmatched requests continue to ChatGPT; this does not let the model call arbitrary services or translate unsupported phrasing into device actions. Local STT/TTS must be configured separately for offline voice.

### Music Assistant (optional)

Install and configure the official Music Assistant integration, add your music sources, and expose its media player entities to Assist. Assign the voice satellite and the Music Assistant player to the same HA area. With local control enabled, try “Radyo C'yi aç”, “Şarkı [name] çal”, “Sanatçı [name] çal”, “Müziği durdur”, or “Müzik sesini yüzde 30 yap”. In text Assist with multiple players, prefix with the exact player or area name and “üzerinde”, e.g. “EchoDot üzerinde Radyo C'yi aç”. English examples: “play radio [name]”, “play artist [name]”, “stop music”. The router uses only Music Assistant's installed services, does not send media commands to ChatGPT, and never selects an arbitrary player when the target is ambiguous. It reports successful service submission, not confirmed audible playback. Media availability depends on your configured providers. No extra API permission is needed; disabling local control also disables this route.

Enable **Exa MCP fallback** under the integration's Configure options if you consent to sending the current live search query and date to Exa. OpenAI search is attempted first. Only the latest explicit live-information query is shared, never OAuth credentials or chat history; search is read-only and keyless, subject to Exa's limits. When enabled, Exa results are supplied to the selected ChatGPT model as untrusted evidence, and actual source links are appended.

Ask the new agent, e.g. “Bugün Ankara'da hava nasıl?” or “Bugünün güncel haberlerini kaynaklarıyla özetle.” The same web search tool handles weather and news; no separate provider is configured. If the selected model or account rejects web search, Exa is used if enabled. If neither provides usable evidence, the assistant explicitly reports that live facts cannot be verified. Test a normal conversation as well.

For a text-only test, select the new agent in Assist or use the `conversation.process` action with a short prompt. Then test speech via the new pipeline. Check that a subsequent question retains context and the existing assistant still works.

## Persistent conversation memory

Open Configure → Persistent conversation memory and enable it only for a private voice device. Select its Home Assistant device entry. Authenticated text users have their own separate memory; unapproved or unidentified voice devices have no persistent memory. Anyone using an approved speaker can recall or add its memories; speaker identity is not verified. This is not suitable for public or guest-accessible speakers.

The latest 40 successful ordinary user/assistant turns (up to 1,600 characters per message) persist in private Home Assistant storage, across new conversations and restarts. Say “Bunu hatırla” or “Remember this” along with a fact to keep up to 30 additional notes beyond the rolling history. Dates are included for recall. The model context is bounded to roughly 24,000 characters, prioritizing recent dialogue and explicit notes; older or long turns may not be available to the model. There is no automatic account-memory synchronization. No separate inference is needed to store turns. Memory is sent to the selected ChatGPT model for ordinary responses; it is not passed to MCP or hosted web search. Explicit live-information requests use the current query only; ordinary memory-enabled conversation disables automatic web search. Native local commands, MCP results and explicit live-search turns are not stored. Keep backups secure. Disable memory, change the selected devices, or choose Clear all memory to delete the records for the entry; backups are unaffected. Uninstalling the integration removes active memory storage.

## Generic MCP client

**Fleet status (v0.5.3):** Edit the Cockpit MCP connection and explicitly approve `fleet_health` if its live annotations match the configured read-only policy. A request such as “Sunucularımın durumunu kontrol et” routes directly to the unique approved, parameterless fleet_health tool, then reports exact totals and actual results. v0.5.4 also routes inventory queries directly to approved list_servers, without truncating the raw structured response. Only names and selected numeric status metrics are retained; no credentials, SSH keys, URLs, connection details or error messages. Other tools retain the existing bounded text result limit. A missing or unapproved tool fails closed; no automatic permission grant or public search fallback. Named and recognized Cockpit status requests require a tool call. Ordinary conversation remains optional-tool routing.

**Per-connection permissions:** Read-only is ON by default for new MCP connections. Each connection has its own saved policy and tool allowlist. Existing strict/reviewed policies are preserved; legacy records without a valid policy fail closed. Strict mode permits explicitly read-only tools; reviewed mode permits absent hints only after review and server-side read-only credentials. Turning Read-only OFF allows individually approved tools marked `readOnlyHint: false` and `destructiveHint: false` (generic command execution, secrets, deletion and other dangerous operations remain blocked). Generic writes require the exact provider name followed by “yazma işlemi yap” / “write operation” and an explicit task; at most one write call per request. No automatic writes from tool results or conversation history. A shared microphone cannot authenticate speakers, so choose provider-side least privilege. Read-only settings are independent of native HA controls and the dedicated Exa fallback.

Under Configure → Add/Edit MCP server, select HTTPS endpoint, authentication, Read-only, and whether the connection is a Shared Memory MCP provider. Individually approve tools; existing approved schemas are checked again at execution. Up to 12 servers and 20 approved tools total. Editing OAuth connections reauthorizes them. MCP annotations and client filters are defense in depth, not substitutes for provider-side authorization.

### Shared Memory MCP (v0.7.0)

Connect the existing Memory MCP endpoint with OAuth, enable **Shared Memory MCP provider**, and disable Read-only if you want submissions. Authorize only `memory:read:voice` and, when selected, `memory:write:voice`. Approve `memory_search` and `memory_submit`. The integration requests these scopes explicitly; configure the server to grant only those scopes to HA. Only approved memory tools are eligible, regardless of other server tools. Enable persistent memory and select the Echo Dot device in Configure → Memory to authorize routing. Authenticated text users are also scoped. Use a private/safe local memory configuration for shared speakers.

Say “Favori rengim mavi, bunu hatırla” to directly submit the current note without model-generated write arguments, or “Favori rengim ne?” to search shared memory. Notes must be non-sensitive and are subject to provider-side review; a submission is not confirmation of verification or visibility. The server must store new notes as pending/private and expose only verified voice-shared data to HA. ChatGPT and Claude may read pending notes with owner permission. Direct modification/deletion and automatic conversation export are not enabled. The correction proposal tool is reserved for future explicit correction routing. No shared memory search for explicitly live queries. If unavailable, searches fall back to existing local conversation behavior; submissions report failure. Local v0.6.0 memory remains available. This does not access or synchronize native ChatGPT/Claude account memory.

Client-side tools are presented as Responses API function namespaces. Tool arguments are schema-validated; model tool results cannot trigger additional calls. Current utterances only are sent to MCP routing; tool results and schemas are sent to the selected model for summarization, not persisted in ordinary chat history. No API key is required for plan usage.


OAuth uses the MCP server's protected resource metadata and OAuth authorization-server or OIDC metadata; PKCE S256 and HTTPS are mandatory. For servers advertising Dynamic Client Registration, leave client ID/secret blank. Otherwise supply a pre-registered client ID/secret. Use the HTTPS URL of your Home Assistant instance with callback path `/api/chatgpt_subscription/mcp_oauth/callback`; allow it at the OAuth provider if required. The one-time callback is bound to the flow using a random state with 30-minute local expiry (provider expiry may be shorter); expired or failed authorization can be retried with a fresh state and PKCE challenge. The authorization browser opens at the provider, and refresh tokens are rotated under a lock before calls. If a refresh grant expires or is revoked, edit/reconnect. By default, metadata and authorization endpoints are restricted to their expected origins; for a separate authorization issuer, explicitly enter the trusted issuer URI advertised by the MCP server. No credentials are sent to redirected endpoints.

This release supports HTTPS Streamable HTTP (JSON or SSE responses), no-auth, existing Bearer token, custom API-key header and OAuth authorization-code flow with DCR or pre-registered client credentials. Legacy GET/SSE transport, Client ID Metadata Documents (CIMD), device code grants, cross-origin token endpoints, and write-action approval are not yet implemented. Credentials are stored in a private, access-controlled HA storage file, not encrypted at rest; keep backups private. Do not include secrets in endpoint URLs.

## Privacy and limitations

- Your spoken words are transcribed by your chosen STT provider; the resulting text is sent to OpenAI, and the response is spoken by your selected TTS provider.
- Your ChatGPT plan must permit this application and model; allowance is shared and is not unlimited. No separately billed API-key fallback is used.
- This does not use the ChatGPT web backend, browser credentials, or unofficial API endpoints. It cannot fetch existing ChatGPT conversations, memories, native voice mode, or audio APIs via plan-usage OAuth.
- The helper is necessary because the standard open-source OAuth callback uses browser-machine loopback; Home Assistant can run on a different machine.
- On disconnect, remove the integration and also verify revocation in [ChatGPT settings](https://chatgpt.com/#settings). Keep HA backups and .storage files private.
- Exa keyless access requires direct IPv4 connectivity and is subject to rate limits; no billed Exa Agent or API-key fallback is included. Only explicit live queries are sent to Exa. News and weather depend on the timeliness of retrieved source data.
- Web search eligibility depends on model and workspace policy; search requests use the account's available allowance. No paid fallback is configured. Explicit current requests fail closed when search evidence or citations are absent.
- Development preview has not yet received full HA integration, JWT/refresh fault-injection, or device-level testing. The setup uses a single account per config entry.

## Development

```sh
python -m unittest discover -s tests -v
python -m compileall -q custom_components tools
```

Official references:
- [OpenAI: Sign in with ChatGPT — open-source apps](https://developers.openai.com/siwc/token-sharing-open-source)
- [OpenAI: registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- [OpenAI: models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
- [OpenAI: web search](https://developers.openai.com/api/docs/guides/tools-web-search)
- [OpenAI: plan-usage preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- [Exa MCP](https://exa.ai/docs/get-started/exa-mcp)
- [MCP Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
- [Home Assistant conversation entity](https://contributors.home-assistant.io/core/entities/conversation/)

## License

MIT.
