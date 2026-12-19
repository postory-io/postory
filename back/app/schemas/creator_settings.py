from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, create_model

from app.services.llm.local_ai_contracts import PROVIDERS

# The one cap on every instruction a user writes for the Postory Agent: the global
# assistant and writer instructions here, and each account's writer instructions and
# "About you" override (``schemas/connectors.py``). They go whole into every writer
# brief, so an unbounded one bloats each turn. 2,000 is well above any real value
# and about 500 tokens.
#
# Only the WRITE models carry it: a value stored before the cap still loads through
# the response models below and is edited down from there. (The per-account list
# ``writer_preferences_list`` is gone, an account's own instructions are
# its ``writer_instructions``; an old stored list is read by nothing and dropped by
# the next save.)
MAX_INSTRUCTIONS_CHARS = 2000

InstructionsText = Annotated[str, Field(max_length=MAX_INSTRUCTIONS_CHARS)]


class SectionPreferences(BaseModel):
    content: str = ""
    enabled: bool = True


_FLAGS = {key: (bool, False) for key in PROVIDERS}
#: One opt-in flag per local subscription provider (``local_ai_contracts.PROVIDERS``), each off by default. Read
#: back, a stored key no provider has any more is ignored.
LocalSubscriptions = create_model("LocalSubscriptions", **_FLAGS)
#: The same flags as a settings save sends them: only those named change (the rest keep their stored value), and
#: a key that is no provider is refused (422), never dropped.
LocalSubscriptionsUpdate = create_model("LocalSubscriptionsUpdate", __config__=ConfigDict(extra="forbid"), **_FLAGS)


class AgentPreferences(BaseModel):
    local_subscriptions: LocalSubscriptions = Field(default_factory=LocalSubscriptions)
    assistant_preferences: SectionPreferences = SectionPreferences()
    writer_preferences: SectionPreferences = SectionPreferences()


class SectionPreferencesUpdate(SectionPreferences):
    content: InstructionsText = ""


class AgentPreferencesUpdate(BaseModel):
    local_subscriptions: LocalSubscriptionsUpdate = Field(default_factory=LocalSubscriptionsUpdate)
    assistant_preferences: SectionPreferencesUpdate = SectionPreferencesUpdate()
    writer_preferences: SectionPreferencesUpdate = SectionPreferencesUpdate()


class CreatorSettingsResponse(BaseModel):
    agent_preferences: AgentPreferences


class CreatorSettingsUpdate(BaseModel):
    agent_preferences: AgentPreferencesUpdate
