"""Fixture plugins for the backend suite (§0 — Testing Strategy & Infrastructure).

Every module in this package is registered from `tests/conftest.py` through
`pytest_plugins`. pytest imports them only after the conftest module body has finished,
i.e. after the environment rewrite and the template-database clone, so nothing here can
break the ordering rule documented at the top of `tests/conftest.py`.
"""
