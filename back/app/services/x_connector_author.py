"""The X avatar variant upgrade: a leaf every X module may import."""


def upgrade_avatar_variant(url: str | None) -> str | None:
    """Swap X's ``_normal`` (48x48) avatar crop for the ``_400x400`` one.

    THE definition (``x_connector_auth`` and ``x_connector_profile`` delegate
    here). ``_400x400`` and not the suffix-less original: the original is
    whatever the user uploaded, unbounded in size, while ``_400x400`` is X's
    largest *standard* square and covers every surface we render (the biggest is
    ~96px, so 400 still has headroom at 2x DPR).
    """
    if not url:
        return url
    return url.replace("_normal.", "_400x400.")
