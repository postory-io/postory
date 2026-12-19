"""Stopped image jobs: settlement-aware copy and persistent subscription failures."""

def rescue_lines(cards: list[dict]) -> list[str]:
    """A stopped turn's lines for the images it was drawing (``agent_run_rescue``, and the
    session's GET once they come: ``sessions/image_offers``): the made ones as:
    func:`grouped_lines` says them, those still being drawn once, with their count (
    three stopped draws said "The image is still being drawn" three times) — they
    land and are charged."""
    from app.agents.graph.pipeline.image_draw import grouped_lines
    from app.agents.graph.pipeline.image_run import failed_line, reply_line
    from app.services.llm.local_ai import provider_of_image

    status = [(c.get("generation") or {}).get("status") for c in cards]
    drawing = [c for c, s in zip(cards, status) if s in ("queued", "running")]
    failed: dict = {}
    for c, s in zip(cards, status):
        if c not in drawing and s not in (None, "succeeded"):
            # By code and by the subscription that drew it: a subscription's failure line names its provider.
            key = ((c.get("generation") or {}).get("error_code"), provider_of_image(c.get("model")))
            failed.setdefault(key, []).append(c)
    lines = grouped_lines([(c, reply_line(c)) for c, s in zip(cards, status) if s in (None, "succeeded")])
    for (code, _), group in failed.items():  # the same failure said once, with its count
        lines.append(reply_line(group[0]) if len(group) == 1 else failed_line(code, len(group), group[0].get("model")))
    # Free and API jobs have different settlement rules even in one stopped turn.
    for free in (True, False):
        group = [card for card in drawing if bool(provider_of_image(card.get("model"))) == free]
        if len(group) == 1:
            lines.append(reply_line(group[0]))
        elif group:
            route = "on your subscription" if free else "and are charged when they land"
            lines.append(f"{len(group)} images already drawing will finish {route} — they "
                         "will show up in this chat and your media library.")
    return lines


def closing_message(closing: dict, cards: list[dict]) -> str:
    """A stopped turn's closing message from its images as they stand (``cards``) and the
    rescue's ``closing`` (its ``reason``, ``failure``, ``language`` and the posts it kept,
    ``counts``): written by the rescue, and anew on each GET until every image is made or
    failed — never "still being drawn" after they came. Kept posts are said first."""
    from app.services.agent_run_rescue import RESCUE_CANCELLED, format_rescue_message

    language = "uk" if closing.get("language") == "uk" else "en"
    reason, failure = str(closing.get("reason") or RESCUE_CANCELLED), closing.get("failure")
    counts = closing.get("counts") or {}
    from app.services.llm.local_ai import error_line

    fact = closing.get("subscription_failure")
    failure_line = (error_line(fact["provider"], fact["code"], fact.get("resets_at"))
                    if isinstance(fact, dict) and fact.get("provider") and fact.get("code")
                    else closing.get("failure_line"))
    lines = rescue_lines(cards)
    if not any(counts.get(k) for k in ("posts_kept", "updates_applied", "posts_archived", "posts_edited",
                                          "drafts_saved")):
        return format_rescue_message(reason, {}, language, failure, " ".join(lines) or None, failure_line=failure_line)
    return " ".join([format_rescue_message(reason, counts, language, failure, failure_line=failure_line), *lines])


