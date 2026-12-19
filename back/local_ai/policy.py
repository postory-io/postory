"""The subscription execution policy for shared reservations; historical prices remain core."""
ELIGIBLE_PARTS = frozenset({"posts", "links", "web_search", "photos", "post_assistant"})


def mark_acts(acts, engine):
    out = {}
    for key, value in acts.items():
        entry = dict(value)
        entry.pop("_sub_pending", None)
        if entry.get("part") in ELIGIBLE_PARTS:
            entry.pop("sub", None)
            if engine:
                entry["sub"] = engine
        out[str(key)] = entry
    return out


def reservation_engine(acts, current):
    """Use the already marked action source, including an explicit API writer inside a subscription chat."""
    sources = {entry.get("sub") for entry in acts.values() if entry.get("part") in ELIGIBLE_PARTS}
    return next(iter(sources)) if len(sources) == 1 else current if not sources else None
