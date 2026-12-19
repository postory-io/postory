"""Mastodon: any server a user names.

* ``instance`` — the server a user typed, made a host; an SSRF-safe client to
  it; its limits (``/api/v2/instance``) and OAuth metadata.
* ``apps`` — Postory's app on each server (``POST /api/v1/apps``), kept in
  ``mastodon_apps``.
* ``oauth`` — connect (authorization code + PKCE) and revoke.
* ``api`` — an account's authenticated calls and what Mastodon's answers mean.
* ``publish`` — a status with its media, a reply chain, delete.

The provider is ``services/networks/mastodon.py``.
"""
