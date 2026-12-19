"""Optional development subscription adapter; excluded from all production images.

The core facade first requires development, this installed package and the authenticated user's
per-provider General settings opt-in. Importing the facade or setting a URL never imports this package.
Calls still require an explicit chat, preset or request source; API is the default. The optional bridge
URL overrides the local Docker address. No adapter code changes the shared graph, tools or prompts.

runtime owns task-local selection and shared accounting, catalogue owns enabled provider readiness and
model rows, policy owns zero-credit execution adjustments; runtime checkpoints actual answered calls.
adk and single adapt the two existing execution doors to bridge requests. Common purpose tuning remains
in app.services.llm.purpose; stable historical receipt/error contracts remain core.
"""
