"""A chat tool chip's content: what one tool call brought into its turn; the media
refs a reply shows, resolved to their links; and a connector file a reply shows, saved to Media by
the user's own click (a voice MiniMax made had no way into Media or Elements).

No prefix and no tags of its own: ``routes/sessions.py`` includes it, which adds the ``/sessions`` prefix and
the ``Sessions`` tag. Do not mount it in ``app/main.py``. The caller's own session only — any other id, whoever asks, is a
404 that says nothing of the content (``services/sessions/tool_sources.py``).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session as SASession

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.session_tool_sources import (
    MediaRefSaved,
    MediaRefSaveRequest,
    MediaRefsResponse,
    ToolSourceResponse,
    ToolWidgetResponse,
)
from app.services.adk_session import get_session
from app.services.loop_safe_locks import run_off_loop
from app.services.chat_attachments import library_audio
from app.services.sessions import media_refs
from app.services.sessions.tool_sources import source_view, widget_view

# Prefix and tag come from `routes/sessions.py`'s router, which includes this one.
router = APIRouter()

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[SASession, Depends(get_db)]


@router.get("/{session_id}/tool-sources/{call_id}", response_model=ToolSourceResponse)
async def get_tool_source(
    session_id: str,
    current_user: CurrentUser,
    db: DbSession,
    call_id: str = Path(max_length=128, description="A tool chip's `source_call_id`."),
) -> ToolSourceResponse:
    """What one tool call of the chat brought into its turn — a web search's results, a read link's page, a
    connector's answer or write — as the agent read it, cut to its first 20 KB."""
    session = await get_session(current_user.id, session_id)
    view = await run_off_loop(source_view, db, current_user.id, session, call_id) if session else None
    if view is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return view


@router.get("/{session_id}/tool-sources/{call_id}/widget", response_model=ToolWidgetResponse)
async def get_tool_widget(
    session_id: str,
    current_user: CurrentUser,
    db: DbSession,
    call_id: str = Path(max_length=128, description="The `source_call_id` of a tool chip that says `has_widget`."),
) -> ToolWidgetResponse:
    """The card a connector of ours draws of one call's answer: its document and what it shows. Kept 30 days; then 404."""
    session = await get_session(current_user.id, session_id, with_events=False)
    view = await run_off_loop(widget_view, db, current_user.id, session, call_id) if session else None
    if view is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return ToolWidgetResponse(**view)


@router.get("/{session_id}/media-refs", response_model=MediaRefsResponse)
async def get_media_refs(
    session_id: str,
    current_user: CurrentUser,
    db: DbSession,
    refs: str = Query(max_length=1024, description="Comma-separated refs a reply shows: a connector's "
                                                   "`<8 hex>:<n>` or a library file id; at most 20 are read."),
) -> MediaRefsResponse:
    """The links behind a reply's media refs — a file this chat's connector calls returned, or one in the user's
    library — each with its kind (image, video, audio or link), name and host. Nothing is downloaded or saved."""
    session = await get_session(current_user.id, session_id, with_events=False)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    items = await run_off_loop(media_refs.resolve, db, current_user.id, session_id, media_refs.parse_refs(refs))
    return MediaRefsResponse(items=items)


@router.post("/{session_id}/media-refs/save", response_model=MediaRefSaved)
async def save_media_ref(
    session_id: str,
    body: MediaRefSaveRequest,
    current_user: CurrentUser,
) -> MediaRefSaved:
    """Save one file this chat's connector calls returned (a reply's `<8 hex>:<n>` ref) to the user's Media, into
    the connection's folder — the same download and save the agent's `save_file` does. The same bytes already in
    Media are that file (`duplicate`). An audio is the chat's "Audio N" from then on (`audio_n`). A ref not this chat's is a 404; a file that could not be fetched or stored
    (an expired link, a full library) a 422 whose detail says why."""
    from app.agents.graph.agent_v2.library_save_file import is_ref, save_refs

    session = await get_session(current_user.id, session_id, with_events=False)
    if session is None or not is_ref(body.ref):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    saved, lines = await run_off_loop(save_refs, current_user.id, session_id, [body.ref.strip()], None)
    if not saved:
        from app.agents.graph.agent_v2.library_save_file import NOT_FOUND_LINE

        if lines == [NOT_FOUND_LINE]:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail=" ".join(lines) or "The file couldn't be saved to Media just now.")
    file = saved[0]
    await library_audio.number_outside(current_user.id, session_id, file)
    return MediaRefSaved(asset_id=file["asset_id"], name=file["name"], media_type=file["media_type"],
                         url=file.get("url"), duration_seconds=file.get("duration_seconds"),
                         duplicate=bool(file.get("duplicate")), voice=file.get("voice"),
                         audio_n=file.get("audio_n"))
