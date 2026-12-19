"""Network registry: one provider per network — text and media rules,
capabilities per account, publishing. Lookup: ``networks.registry.get_provider``.

Kept empty on purpose: ``post_length`` and the connectors import single provider
modules at import time, and the registry pulls them all in.
"""
