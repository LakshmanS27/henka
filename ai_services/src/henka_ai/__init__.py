"""Optional AI investigations; importing this package performs no inference."""

from henka_ai.config import ProviderProfile, load_profiles, public_profiles

__all__ = ["ProviderProfile", "enhance_report", "load_profiles", "public_profiles"]


async def enhance_report(*args, **kwargs):
    """Lazily load orchestration so provider inspection remains inexpensive."""
    from henka_ai.investigation import enhance_report as enhance

    return await enhance(*args, **kwargs)
