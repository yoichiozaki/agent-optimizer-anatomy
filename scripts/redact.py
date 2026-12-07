"""Remove secrets from collected JSON before it is written to data/raw."""

from __future__ import annotations

import re

REDACTED = "<redacted>"
# Environment-variable style names that hold secrets.
_SECRET_NAME = re.compile(r"(CONNECTION_STRING|SECRET|TOKEN|PASSWORD|API_KEY|ACCESS_KEY|ACCOUNT_KEY|SAS)")
_SECRET_VALUE = re.compile(r"(InstrumentationKey|AccountKey|SharedAccessSignature|sig)=[^;&\"\s]+", re.IGNORECASE)


def _is_secret_name(name: str) -> bool:
    return name.isupper() and bool(_SECRET_NAME.search(name))


def redact(value):
    if isinstance(value, dict):
        if isinstance(value.get("name"), str) and "value" in value and _is_secret_name(value["name"]):
            return {**value, "value": REDACTED}
        return {k: (REDACTED if isinstance(k, str) and _is_secret_name(k) and isinstance(v, str) else redact(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return _SECRET_VALUE.sub(lambda m: f"{m.group(1)}={REDACTED}", value)
    return value
