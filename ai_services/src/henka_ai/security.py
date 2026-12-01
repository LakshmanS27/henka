"""Best-effort redaction before source leaves the process; policy still owns egress."""

import re

_SECRET = re.compile(
    r"(?i)(\b(?:api[_-]?key|access[_-]?token|secret|password|authorization)\b\s*[:=]\s*)"
    r"(?:[\"'][^\"'\n]{4,}[\"']|[^\s,;}{]{4,})"
)
_TOKEN = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16})\b")
_PEM = re.compile(r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----", re.DOTALL)


def redact(text: str) -> str:
    return _TOKEN.sub(
        "[REDACTED]", _SECRET.sub(r"\1[REDACTED]", _PEM.sub("[REDACTED PRIVATE KEY]", text))
    )


def redact_value(value):
    """Preserve JSON structure while redacting text values."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: redact_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    return value
