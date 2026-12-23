"""Normal-login MCP delivery approval contract."""
from typing import Literal, Optional

from pydantic import BaseModel

# The ONE shape of "the reply this post answers", shared with the web post and
# scheduled-post responses. `reply_target.read_target` always builds a url, so
# a second model with an optional one only made the two surfaces disagree (the
# generated FE types then refused to assign one to the other). `schemas/post`
# imports nothing but `post_media`, so this closes no cycle.
from app.schemas.post import ReplyTargetResponse


class McpApprovalMedia(BaseModel):
    id: str
    url: str
    mime_type: str
    file_name: str


class McpApprovalPart(BaseModel):
    n: int
    text: str
    chars: int
    media: int
    media_ids: list[str]
    attachments: list[McpApprovalMedia]


class McpApprovalAccount(BaseModel):
    connection_id: str
    #: x, threads or bluesky (``mcp/publish_preview``); absent on a proposal
    #: minted before it was sent.
    platform: Optional[str] = None
    handle: Optional[str] = None
    #: Shown when ``handle`` is missing, before falling back to the bare id.
    #: Populated by ``mcp/publish_ops`` (preview builder) once it sends it.
    display_name: Optional[str] = None


class McpApprovalPreview(BaseModel):
    account: McpApprovalAccount
    #: Always an immediate delivery: a schedule asks for no approval since MCP
    #: so ``schedule`` and its ``scheduled_at`` left.
    kind: Literal["publish"]
    post_id: str
    parts: list[McpApprovalPart]
    community_id: Optional[str] = None
    share_with_followers: bool
    #: Set only when the delivery is a reply ("Replying to @author"). Without
    #: this field pydantic drops the key the MCP preview already carries, so a
    #: reply would look like an ordinary post on the approval screen.
    #:
    #: ``author`` and ``text`` on it are THIRD-PARTY content — somebody else's X
    #: reply, snapshotted when the draft was written. Display strings only: the
    #: page renders them as text, never as markup and never as something it acts
    #: on.
    reply_to: Optional[ReplyTargetResponse] = None


class McpApprovalResponse(BaseModel):
    state: Literal["pending", "approved", "denied", "consumed", "expired", "revoked", "changed"]
    expires_at: Optional[str] = None
    #: Which AI app is asking — the DCR client's self-declared ``client_name``
    #: ("Claude", "ChatGPT"), resolved by ``services/publish/notify``, which
    #: already caps it at 60 characters. Third-party text: a display string
    #: only, never markup, never anything the page acts on. ``None`` when the
    #: proposal is gone (``expired``) or the name was never registered.
    client_name: Optional[str] = None
    #: ``ai_app`` | ``api_key`` and the name alone
    #: (``mcp_client_names.identity_fields``): the page words a key's prefix
    #: per locale; ``client_name`` stays the English "API key · <name>".
    client_kind: Optional[Literal["ai_app", "api_key"]] = None
    client_label: Optional[str] = None
    #: One delivery (``preflight_publish``).
    preview: Optional[McpApprovalPreview] = None
    #: An ``answer_replies`` batch: one preview per reply, approved or denied
    #: together. Exactly one of ``preview`` / ``items`` is set.
    items: Optional[list[McpApprovalPreview]] = None
    cost: Optional[dict] = None
    #: An ``answer_replies`` batch only (``confirm_store.KIND_REPLIES``): the
    #: gap the queued replies are stamped apart once this decision is made.
    #: Every item previews as a publish-now delivery, because the absolute
    #: times do not exist until the user approves — so this is the only thing
    #: on the response that says the batch is spread out at all, and the page
    #: renders one sentence from it. ``None`` for every other kind.
    spacing_seconds: Optional[int] = None


class McpApprovalDecisionRequest(BaseModel):
    allow: bool


class McpPendingApproval(BaseModel):
    """One waiting proposal, as the AI-apps page lists it.

    Deliberately NOT a preview: no post text, no media, no draft id. The page
    says what is waiting and links to the approval screen, which is where the
    content the user is approving is actually shown.
    """
    proposal_id: str
    #: The DCR client's self-declared name, capped and display-only — the same
    #: value, from the same resolver, as ``McpApprovalResponse.client_name``.
    client_name: Optional[str] = None
    #: As ``McpApprovalResponse.client_kind`` / ``client_label``.
    client_kind: Optional[Literal["ai_app", "api_key"]] = None
    client_label: Optional[str] = None
    #: ``bulk`` is one ``answer_replies`` batch, approved as a unit.
    kind: Literal["publish", "bulk"]
    #: Deliveries in this proposal: 1 for a single publish.
    count: int
    #: The account the first delivery targets, by its one label: ``@handle · X``, ``My Server · Discord``.
    account_label: Optional[str] = None
    expires_at: Optional[str] = None


class McpPendingApprovalsResponse(BaseModel):
    items: list[McpPendingApproval]
