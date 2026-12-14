"""Input guardrails applied before any text reaches the LLM, logs or the database."""

import re

_CARD_CANDIDATE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_CVV = re.compile(r"\b(cvv|cvc|security code)\b\D{0,10}\d{3,4}\b", re.IGNORECASE)
_AADHAAR = re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b")
_PASSWORD = re.compile(r"\b(password|passcode|otp|pin)\b(\s*(is|:|=)\s*)(\S+)", re.IGNORECASE)


def _luhn_ok(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def redact_pii(text: str) -> str:
    """Mask payment cards (Luhn-valid), CVVs, Aadhaar-style IDs and shared secrets."""

    def card(match: re.Match) -> str:
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            return f"[CARD ••••{digits[-4:]}]"
        return match.group()

    text = _CARD_CANDIDATE.sub(card, text)
    text = _CVV.sub(lambda m: f"{m.group(1)} [REDACTED]", text)
    text = _AADHAAR.sub("[ID REDACTED]", text)
    text = _PASSWORD.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)
    return text
