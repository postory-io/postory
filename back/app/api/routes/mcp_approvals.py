"""Owner-only, normal-login approval. Register before the MCP mount."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.mcp.errors import Unavailable
from app.models.user import User
from app.schemas.mcp_approval import (
    McpApprovalDecisionRequest,
    McpApprovalResponse,
    McpPendingApprovalsResponse,
)
from app.services import mcp_approvals as service

router = APIRouter(prefix="/mcp/approvals", tags=["mcp-approvals"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]
ProposalId = Annotated[str, Path(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")]


@router.get("", response_model=McpPendingApprovalsResponse)
def list_mcp_approvals(current_user: CurrentUser, db: DbSession):
    """What is waiting on the signed-in user right now. Never a post's text."""
    try:
        return service.list_pending(db, current_user)
    except Unavailable as exc:
        raise HTTPException(status_code=503, detail="Approval is temporarily unavailable") from exc


@router.get("/{proposal_id}", response_model=McpApprovalResponse)
def get_mcp_approval(proposal_id: ProposalId, current_user: CurrentUser, db: DbSession):
    try:
        return service.get_approval(db, current_user, proposal_id)
    except Unavailable as exc:
        raise HTTPException(status_code=503, detail="Approval is temporarily unavailable") from exc


@router.post("/{proposal_id}/decision", response_model=McpApprovalResponse)
def decide_mcp_approval(
    proposal_id: ProposalId, body: McpApprovalDecisionRequest,
    current_user: CurrentUser, db: DbSession,
):
    try:
        return service.decide_approval(db, current_user, proposal_id, allow=body.allow)
    except Unavailable as exc:
        raise HTTPException(status_code=503, detail="Approval is temporarily unavailable") from exc
