"""The creator's voice for a writer brief: their style profile, no search.

Who gets the writing profile: every writer that writes
NEW wording; never one that keeps the user's words. The switch («…»)
and the 10-post gate are ``voice_profile.usable_voice_text``'s alone, read once into
the account's context (``session_connection_state``) or by ``assistant_parts``.

=================================================  =======  ====================================
writer                                             profile  where
=================================================  =======  ====================================
Home/Studio create, regenerate (not FORMAT)        yes      dispatch._voice_examples
network versions of a new post                     yes      versions._account_style
versions re-adapted after an edit                  yes      edit_versions (versions._account_style)
chat edit ``rewrite`` (one post, one network's     yes      edits._run_edit_op → edit_briefs
version: that account's profile)
thread rewrite by the edit writer (tone, style,    yes      thread_rewrites → edits._run_edit_op
shorten: the model keeps the words a cut keeps)
chat edit ``polish`` (a named change, the user's   no       edit_briefs
words), ``translate``, the last-try shrink
thread planner's added part, or an expansion it    yes      thread_profile: re-plan with the block
writes itself
thread planner's remove, reorder, split, merge     no       thread_edits: structural, user's words
Formatter / in-modal typed instruction             yes      assistant_parts.wants_profile
in-modal Improve                                   yes      assistant_parts.wants_profile
in-modal / Formatter Adapt                         yes      assistant_parts (Adapt's own block)
Fix, Translate, Cut to N, Shorten, Make a thread   no       assistant_parts.wants_profile
reply drafts (chat, AI apps)                       yes      reply_prep_ops ``writing_profile`` (S3),
                                                            beside ``writer_instructions``
=================================================  =======  ====================================

A typed instruction may itself be a fix or a translation: the model reads it, and the
block tells it a fix, a cut or a translation keeps the creator's own words (
no code reads the instruction's words).
"""

from typing import Any, Mapping, Optional

from app.agents.shared.fence import fence

#: The profile's section in an edit or rewrite brief and in an assistant prompt.
REWRITE_PROFILE_HEADER = "## The creator's writing profile on this account"

_REWRITE_PROFILE_HOW = (
    "Where this edit writes new wording (a rewrite, a new tone or style, an expansion), write it "
    "the way this creator writes on this account: their tone, punctuation, casing, typical length, "
    "emoji and hashtag habits and phrases. The user turned this profile on, so the emoji and "
    "hashtags it shows count as asked for in wording you write new. The instruction comes first: "
    "where it asks for another tone, length or form, follow it. A fix, a cut or a translation keeps "
    "the creator's own words, and words the edit keeps stay as they are. The example posts show the "
    "style only: never copy their content or topics, and never switch to their language. A phrase "
    "typical of the profile goes in only where it fits what the post already says: never as a new "
    "feeling, claim or fact."
)


def voice_profile_block(sc_data: Any) -> str:
    """The account's style profile as the brief's voice block, or "" when there is none.

    ``sc_data`` is an account's ``_social_connection_data``
    (``session_connection_state``), which already resolved the profile — the
    user's edit while auto is off, else the built one — and left it "" when voice
    matching is off, the account has under 10 posts or no profile was built. The
    caller decides by emptiness, never by the words. Fenced in its tag: the
    user's own edit of it is their text (``fence``).
    """
    if not isinstance(sc_data, Mapping):
        return ""
    profile = sc_data.get("voice_profile")
    return fence("writing-profile", profile) if isinstance(profile, str) else ""


def rewrite_profile_block(profile: Optional[str]) -> str:
    """The profile as a rewrite's section (header, profile, how to use it), or ""."""
    profile = (profile or "").strip()
    return f"{REWRITE_PROFILE_HEADER}\n{profile}\n{_REWRITE_PROFILE_HOW}" if profile else ""


def post_voice_profile(state: Any, post: Optional[Mapping], account_id: Optional[str] = None) -> str:
    """The writing profile of the account an edited text is for: ``account_id`` (one
    network's version), else the post's main account (``post_limits.main_account_id``: its own,
    else the one it was written for), else the chat's main one — read from the chat's
    account contexts, else loaded as a create turn's destination account is (``destination_account._load_context``)."""
    from app.agents.graph.pipeline.versions import chat_accounts
    from app.agents.tools.post_limits import main_account_id

    target = str(account_id or main_account_id(state, post))
    if not target or target == str(state.get("social_connection_id") or ""):
        return voice_profile_block(state.get("_social_connection_data"))
    for cid, _platform, context in chat_accounts(state)[1:]:
        if str(cid) == target:
            return voice_profile_block(context)
    from app.agents.graph.pipeline.destination_account import _load_context

    return voice_profile_block(_load_context(state, target))
