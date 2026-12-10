import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.deps import Context, deny_in_demo, get_context, require_role
from app.core.security import new_invite_token
from app.models import Invitation, Membership, Role
from app.schemas import (
    InviteCreatedOut,
    InviteIn,
    InviteOut,
    MembershipOut,
    MembershipUpdateIn,
)

router = APIRouter(prefix="/members", tags=["members"])
owner_only = require_role(Role.owner)


@router.get("", response_model=list[MembershipOut])
def list_members(ctx: Context = Depends(get_context)) -> list[Membership]:
    # Explicit tenant filter: RLS also shows the caller's own memberships elsewhere.
    return list(
        ctx.db.scalars(
            select(Membership)
            .where(Membership.tenant_id == ctx.tenant.id)
            .order_by(Membership.created_at)
        ).all()
    )


@router.patch("/{membership_id}", response_model=MembershipOut)
def update_member(
    membership_id: uuid.UUID, body: MembershipUpdateIn, ctx: Context = Depends(owner_only)
) -> Membership:
    m = ctx.db.scalar(
        select(Membership).where(
            Membership.id == membership_id, Membership.tenant_id == ctx.tenant.id
        )
    )
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")

    loses_owner = (
        m.role == Role.owner
        and m.is_active
        and ((body.role is not None and body.role != Role.owner) or body.is_active is False)
    )
    if loses_owner:
        owners = ctx.db.scalar(
            select(func.count())
            .select_from(Membership)
            .where(
                Membership.tenant_id == ctx.tenant.id,
                Membership.role == Role.owner,
                Membership.is_active.is_(True),
            )
        )
        if (owners or 0) <= 1:
            raise HTTPException(status.HTTP_409_CONFLICT, "A business must keep at least one owner")

    if body.role is not None:
        m.role = body.role
    if body.is_active is not None:
        m.is_active = body.is_active
    ctx.db.commit()
    return m


@router.get("/invites", response_model=list[InviteOut])
def list_invites(ctx: Context = Depends(owner_only)) -> list[Invitation]:
    return list(
        ctx.db.scalars(
            select(Invitation)
            .where(Invitation.tenant_id == ctx.tenant.id)
            .order_by(Invitation.created_at.desc())
        ).all()
    )


@router.post("/invites", response_model=InviteCreatedOut, status_code=status.HTTP_201_CREATED)
def create_invite(body: InviteIn, ctx: Context = Depends(owner_only)) -> InviteCreatedOut:
    deny_in_demo(ctx, "Inviting people")
    already = ctx.db.scalar(
        select(Membership).where(
            Membership.tenant_id == ctx.tenant.id,
            Membership.is_active.is_(True),
            Membership.user.has(email=body.email),
        )
    )
    if already:
        raise HTTPException(status.HTTP_409_CONFLICT, "That person is already a member")

    s = get_settings()
    token, token_hash = new_invite_token(ctx.tenant.id)
    inv = Invitation(
        tenant_id=ctx.tenant.id,
        email=body.email,
        role=body.role,
        token_hash=token_hash,
        invited_by=ctx.user.id,
        expires_at=datetime.now(UTC) + timedelta(hours=s.invite_ttl_hours),
    )
    ctx.db.add(inv)
    ctx.db.commit()
    return InviteCreatedOut(
        **InviteOut.model_validate(inv).model_dump(),
        token=token,
        invite_url=f"{s.web_base_url}/accept-invite?token={token}",
    )


@router.delete("/invites/{invite_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invite(invite_id: uuid.UUID, ctx: Context = Depends(owner_only)) -> None:
    inv = ctx.db.scalar(
        select(Invitation).where(Invitation.id == invite_id, Invitation.tenant_id == ctx.tenant.id)
    )
    if inv is None or inv.accepted_at:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invite not found")
    inv.revoked_at = datetime.now(UTC)
    ctx.db.commit()
