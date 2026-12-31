# ChatGPT Subscription for Home Assistant

Experimental independent HACS custom integration for the official Sign in with ChatGPT plan-usage flow. This is not an official Home Assistant or OpenAI integration.

**0.1.0 development preview:** Not yet tested against a live Home Assistant instance or an authenticated ChatGPT plan. Do not deploy to a production instance without a backup and code review.

## Features

- A separate `chatgpt_subscription` integration and Assist conversation entity; does not replace `openai_conversation`.
- Official dynamic OAuth client, PKCE S256, state and nonce verification, signed OIDC identity verification.
- Account-specific model catalog and test inference during setup.
- Refresh-token rotation serialized per entry; protected local credential storage. Revocation attempted on removal.
- Text responses suitable for Home Assistant's existing speech-to-text and text-to-speech.
- Conversation context comes from the current Home Assistant chat session, with a bounded recent history.
- Turkish and English setup translations.
- No Home Assistant device-control tools in this initial version.

## Installation (development testing only)

Requires Home Assistant 2026.12 or newer (target, not verified minimum). Back up Home Assistant first.

1. In HACS, add `https://github.com/bmericc/ha-chatgpt-subscription` as a custom repository of type Integration, then install it. For manual testing, copy `custom_components/chatgpt_subscription` to your configuration's `custom_components`.
2. Restart Home Assistant and use Settings → Devices & services → Add integration → ChatGPT Subscription.
3. On the same computer where your browser runs (not the HA server), download and inspect [tools/login_helper.py](tools/login_helper.py). Run `python3 login_helper.py`. This uses only Python's standard library.
4. Start "Continue with ChatGPT" in the integration setup. Copy the authorization link into the helper when prompted. The helper opens the official authorization page and listens only on 127.0.0.1:1455. Sign in to the intended account and explicitly allow plan usage.
5. Paste the single-use callback URL shown in your local terminal directly into the Home Assistant form over HTTPS or a trusted local connection. Never share the URL in chats, screenshots, logs or issue reports. The helper does not receive or handle refresh/access tokens.
6. Choose an available model and complete the setup. A short inference request verifies access.
7. Create a separate Assist pipeline using the new ChatGPT Subscription conversation agent, with your existing Turkish STT and TTS. Assign it to a compatible voice satellite or a second assistant on your device. Keep your existing pipeline unchanged.

For a text-only test, select the new agent in Assist or use the `conversation.process` action with a short prompt. Then test speech via the new pipeline. Check that a subsequent question retains context and the existing assistant still works.

## Privacy and limitations

- Your spoken words are transcribed by your chosen STT provider; the resulting text is sent to OpenAI, and the response is spoken by your selected TTS provider.
- Your ChatGPT plan must permit this application and model; allowance is shared and is not unlimited. No separately billed API-key fallback is used.
- This does not use the ChatGPT web backend, browser credentials, or unofficial API endpoints. It cannot fetch existing ChatGPT conversations, memories, native voice mode, or audio APIs via plan-usage OAuth.
- The helper is necessary because the standard open-source OAuth callback uses browser-machine loopback; Home Assistant can run on a different machine.
- On disconnect, remove the integration and also verify revocation in [ChatGPT settings](https://chatgpt.com/#settings). Keep HA backups and .storage files private.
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
- [Home Assistant conversation entity](https://contributors.home-assistant.io/core/entities/conversation/)

## License

MIT.
