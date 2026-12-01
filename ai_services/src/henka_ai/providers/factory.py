import httpx

from henka_ai.config import ProviderProfile
from henka_ai.providers.anthropic import AnthropicProvider
from henka_ai.providers.base import ModelProvider
from henka_ai.providers.local import LocalProvider
from henka_ai.providers.openai import OpenAIProvider


def create_provider(
    profile: ProviderProfile, *, transport: httpx.AsyncBaseTransport | None = None
) -> ModelProvider:
    if profile.provider == "anthropic":
        return AnthropicProvider(profile, transport=transport)
    if profile.provider == "local":
        return LocalProvider(profile, transport=transport)
    return OpenAIProvider(profile, transport=transport)
