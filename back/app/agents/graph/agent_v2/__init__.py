"""Postory Agent chat v2: one agent answers the Home chat (option F).

Built beside today's graph and run for every user's Home chat while
``settings.agent_v2_enabled`` is on (``services/agent_runner``). ``workflow.build_agent_workflow``
is the graph; import it from there (this package imports nothing, so a reader of a saved chat
loads no graph).
"""
