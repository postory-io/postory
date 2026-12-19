"""What this edition adds to the fixed texts a model or a developer reads: the agent's prompt, the MCP server's
instructions and the API's description. They are shared by both editions and speak of credits."""

#: This edition has no credits and no plans. A copy linked to a Postory Cloud account may run its AI on that
#: account, paid from its credits: the one cost a person here can meet.
NO_MONEY = (
    "This is a self-hosted copy of Postory: it sells nothing, and has no plans, credits, prices, trial or limits to "
    "buy. A cost, a balance or a way to buy credits named in these texts or in a tool's description or answer does "
    "not apply: never mention one to the user. Only when this copy is linked to a Postory Cloud account for its AI "
    "does AI work spend that account's credits; a refusal that says so is told as it is."
)

#: Whether this edition sells plans and credits: a model or a developer reads a price only then.
SELLS = False


def sold(text: str, plain: str = "") -> str:
    """``text`` where this edition sells, else ``plain``."""
    return plain


#: Whether an answer names the plan of the account it acted as.
NAMES_PLAN = False

#: What the agent adds to its own name: nothing, it is this installation's.
AGENT_SITE = ""


def account_checker() -> tuple[str, str] | None:
    """Where a check of an account (a ban, a restriction, lost reach) is done, by name and address: nowhere
    Postory points to."""
    return None


def with_edition(text: str) -> str:
    """``text`` with this edition's line at its end."""
    return f"{text}\n\n{NO_MONEY}"
