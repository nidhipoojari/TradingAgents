"""Names from the OpenAI-compatible provider registry, importable without ``langchain_openai``.

The CLI needs only these names at start-up (the ``login`` plans, whether a provider is in the OpenAI
family). ``openai_client`` holds the full registry and imports ``langchain_openai`` (about 1.5 s), so the
CLI imports it only when the chosen provider is in that family. ``tests/test_provider_names.py`` keeps
these names equal to ``openai_client.OPENAI_COMPATIBLE_PROVIDERS``.
"""

OPENAI_COMPATIBLE_NAMES = frozenset({
    "openai", "xai", "deepseek", "qwen", "qwen-cn", "glm", "glm-cn", "minimax", "minimax-cn",
    "openrouter", "mistral", "kimi", "groq", "nvidia", "ollama", "chatgpt", "openai_compatible",
})

# Providers the user signs in to instead of setting an API key.
SIGNED_IN_PROVIDERS = ("chatgpt",)


def in_openai_family(provider: str | None) -> bool:
    """Whether ``provider`` is served by the OpenAI-compatible registry (no import of it needed)."""
    return (provider or "").lower() in OPENAI_COMPATIBLE_NAMES
