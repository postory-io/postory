"""RSS / Atom feeds to Studio drafts.

``fetch`` (one guarded conditional GET) → ``parse`` (RSS 2.0 / 1.0 / Atom on
lxml) → ``ingest`` (store new items; the first poll seeds) → ``drafts`` (one
Studio turn per new item through ``studio``, saved by ``save_session_post``,
placed by the feed's mode) → ``notify``. ``sources`` is the web's CRUD;
``tasks/feeds`` runs the hourly poll. Tables: ``models/feed.py``. Dev-only
flags (``config.py``, off in production): ``feeds_allow_private_targets``,
``feeds_stub_studio_turn``.
"""
