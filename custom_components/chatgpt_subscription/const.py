"""Constants for ChatGPT Subscription."""
DOMAIN = "chatgpt_subscription"
NAME = "ChatGPT Subscription for Home Assistant"
ISSUER = "https://auth.openai.com"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
DISCOVERY = ISSUER + "/.well-known/openid-configuration"
RESOURCE = "https://api.openai.com/v1"
REDIRECT = "http://127.0.0.1:1455/auth/callback"
DYNAMIC_CLIENT = "dynamic_agent_client"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
REQUIRED_SCOPES = {"offline_access", "resource.invoke", "chatgpt.tokens.use.direct"}
DEFAULT_PROMPT = (
    "You are a helpful voice assistant. Answer in the language of the user. "
    "Use concise natural spoken sentences, without Markdown. "
    "Local Home Assistant commands are handled separately. You have no device-control tools; never claim to have changed a device or read its state."
)
