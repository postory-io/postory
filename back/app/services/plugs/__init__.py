"""Auto-plug: a post's reply and/or repost, sent once its
delivery gets N likes within a window the user set in the composer.

* ``config`` — the plug on the post (``posts.plug_*``) and its save checks;
* ``runs`` — one ``post_plug_runs`` row per published delivery: started by
  the publisher's outcome paths, canceled by a delete from the platform,
  summarised for the post payloads;
* ``check`` — a run's turn under beat ``check-auto-plugs`` (``schedule`` says
  when): read the likes, fire the actions exactly once, settle;
* ``fire`` and ``x_api`` / ``bluesky_api`` / ``threads_api`` — the network
  calls, outcomes as ``codes``; ``notify`` — the bell on a failure.

MCP's ``set_auto_plug`` and ``PUT /api/v1/drafts/{id}/auto-plug`` write it
through the same ``config`` and ``runs.save_plug``;
a plug an app set keeps its grant (``posts.plug_mcp_grant_id``), and
revoking that grant removes it (``runs.remove_grant_plugs``). No credits: the
plug is part of the delivery, as the first comment is.
"""
