"""The words of the letter about a channel whose authorization ended."""


def connection_auth_context(
    *, platform_label: str, handle: str, handle_prefix: str, removed: bool
) -> dict:
    """What a ``connection_auth_expired`` send passes: its body, its button and, in
    the removed state, its own subject (the headline too) and preheader. The send
    path (``tasks/connection_auth_alerts``) and the admin preview both read it."""
    context = {
        "platform_label": platform_label,
        "handle": handle,
        "handle_prefix": handle_prefix,
        "removed": removed,
        "cta_url": "/settings/channels" if removed else "/accounts",
        "cta_label": "Open Channels" if removed else "Reconnect account",
    }
    if removed:
        # Sent before or after the pass that removes the channel, so neither says when.
        context |= {
            "subject": f"Postory lost access to your {platform_label} channel",
            "preheader": (
                "Postory removes the channel and its data. Connect it again to keep publishing."
            ),
        }
    return context
