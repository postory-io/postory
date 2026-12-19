"""Sanitize user-supplied text before passing into LLM prompts.

Two responsibilities:
- redact_pii: strip emails / phone numbers so the LLM can't echo them.
- wrap_user_data: enclose untrusted content in delimiter tags. Combined with
  the system-message guard added to each prompt, this reduces the chance of a
  malicious bio/post overriding instructions ("Ignore previous instructions…").
"""

import re

_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
# Catches +1 (415) 555-1234, 415-555-1234, +380 50 123 45 67, etc. 9–15 digits.
_PHONE_RE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{8,18}\d(?!\w)")


def redact_pii(text: str) -> str:
    if not text:
        return text
    text = _EMAIL_RE.sub("[email]", text)
    text = _PHONE_RE.sub("[phone]", text)
    return text


def wrap_user_data(text: str, *, tag: str = "user_data") -> str:
    """Wrap untrusted text in delimiter tags. Neutralizes any closing tag in
    the input so the user can't break out of the wrapper — case-insensitive
    and whitespace-tolerant (`</Post >` counts too)."""
    if text is None:
        text = ""
    safe = re.sub(rf"<\s*/\s*{re.escape(tag)}", f"</ {tag}", text, flags=re.IGNORECASE)
    return f"<{tag}>\n{safe}\n</{tag}>"
