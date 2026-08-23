import re
import uuid
from typing import Any

from fastapi import Request

from ..storage import Storage
from ..repositories import get_tenant_repository
from ..authorization.dependencies import require_global_admin, require_org_permission, require_authenticated
from ..authorization.policies import is_global_admin


def create_organizations_router(APIRouter: Any, HTTPException: Any):
    from .schemas import OrganizationCreate, TeamCreate, ProjectCreate, MembershipCreate, InvitationAccept, InvitationCreate, InvitationClaim

    router = APIRouter(prefix="/organizations", tags=["organizations"])
    tenant = get_tenant_repository()
    # Keep route code readable while routing every tenant operation through the
    # selected backend repository rather than the legacy Storage class.
    Storage = tenant

    def validate_name_slug(name: str, slug: str):
        if not name.strip() or len(name) > 200:
            raise HTTPException(status_code=400, detail="name must be non-empty and at most 200 characters")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", slug):
            raise HTTPException(status_code=400, detail="slug must be lowercase letters, numbers, and hyphens")

    @router.get("")
    async def list_organizations(request: Request):
        user = getattr(request.state, "user", None)
        if is_global_admin(user):
            rows = Storage.list_organizations()
        elif user:
            rows = Storage.list_organizations_for_user(user["user_id"])
        elif getattr(request.state, "auth_required", False):
            raise HTTPException(status_code=401, detail="authentication required")
        else:
            rows = []
        return [{"org_id": o, "name": n, "slug": s, "created_at": created} for o, n, s, created in rows]

    @router.post("")
    async def create_organization(body: OrganizationCreate, request: Request):
        require_global_admin(request)
        validate_name_slug(body.name, body.slug)
        org_id = str(uuid.uuid4())
        try:
            owner = getattr(request.state, "user", None)
            Storage.create_organization(org_id, body.name.strip(), body.slug, owner_id=owner.get("user_id") if owner else None)
            from ..audit import record
            record("organization.created", actor_id=owner.get("user_id") if owner else None, resource_type="organization", resource_id=org_id, organization_id=org_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        return {"org_id": org_id, "name": body.name.strip(), "slug": body.slug}

    @router.post("/{org_id}/teams")
    async def create_team(org_id: str, body: TeamCreate, request: Request):
        require_org_permission(request, org_id, "projects:manage")
        validate_name_slug(body.name, body.slug)
        team_id = str(uuid.uuid4())
        try:
            Storage.create_team(team_id, org_id, body.name.strip(), body.slug)
            from ..audit import record
            record("team.created", actor_id=request.state.user["user_id"], resource_type="team", resource_id=team_id, organization_id=org_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"team_id": team_id, "org_id": org_id, "name": body.name.strip(), "slug": body.slug}

    @router.get("/{org_id}/teams")
    async def list_teams(org_id: str, request: Request):
        require_org_permission(request, org_id, "projects:read")
        return [{"team_id": t, "org_id": o, "name": n, "slug": s, "created_at": created} for t, o, n, s, created in Storage.list_teams(org_id)]

    @router.post("/{org_id}/projects")
    async def create_project(org_id: str, body: ProjectCreate, request: Request):
        require_org_permission(request, org_id, "projects:manage", team_id=body.team_id)
        validate_name_slug(body.name, body.slug)
        project_id = str(uuid.uuid4())
        try:
            Storage.create_project(project_id, org_id, body.team_id, body.name.strip(), body.slug)
            from ..audit import record
            record("project.created", actor_id=request.state.user["user_id"], resource_type="project", resource_id=project_id, organization_id=org_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"project_id": project_id, "org_id": org_id, "team_id": body.team_id, "name": body.name.strip(), "slug": body.slug}

    @router.get("/{org_id}/projects")
    async def list_projects(org_id: str, request: Request):
        require_org_permission(request, org_id, "projects:read")
        return [{"project_id": p, "org_id": o, "team_id": t, "name": n, "slug": s, "created_at": created} for p, o, t, n, s, created in Storage.list_projects(org_id)]

    @router.post("/{org_id}/memberships")
    async def add_membership(org_id: str, body: MembershipCreate, request: Request):
        require_org_permission(request, org_id, "memberships:manage", team_id=body.team_id, project_id=body.project_id)
        try:
            actor = getattr(request.state, "user", None)
            Storage.add_membership(body.user_id, org_id, body.role, body.team_id, body.project_id, status=body.status, invited_by=actor.get("user_id") if actor else None)
            from ..audit import record
            record("membership.changed", actor_id=actor.get("user_id") if actor else None, resource_type="membership", resource_id=body.user_id, organization_id=org_id, metadata={"role": body.role, "status": body.status})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"user_id": body.user_id, "org_id": org_id, "team_id": body.team_id, "project_id": body.project_id, "role": body.role}

    @router.post("/{org_id}/invitations")
    async def invite_member(org_id: str, body: InvitationCreate, request: Request):
        require_org_permission(request, org_id, "memberships:manage", team_id=body.team_id, project_id=body.project_id)
        try:
            actor = getattr(request.state, "user", None)
            import hashlib
            import secrets
            import time
            invitation_id = "inv_" + secrets.token_urlsafe(12)
            token = "gs_inv_" + secrets.token_urlsafe(32)
            expires_at = body.expires_at or int(time.time()) + 7 * 24 * 60 * 60
            if expires_at <= int(time.time()):
                raise ValueError("invitation expiry must be in the future")
            Storage.create_invitation(invitation_id, org_id, body.email.strip().lower(), body.role, hashlib.sha256(token.encode()).hexdigest(), expires_at, actor["user_id"], body.team_id, body.project_id)
            from ..audit import record
            record("invitation.created", actor_id=actor["user_id"], resource_type="invitation", resource_id=invitation_id, organization_id=org_id, metadata={"role": body.role, "email": body.email.strip().lower(), "expires_at": expires_at})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"invitation_id": invitation_id, "token": token, "org_id": org_id, "team_id": body.team_id, "project_id": body.project_id, "role": body.role, "expires_at": expires_at}

    @router.post("/{org_id}/invitations/accept")
    async def accept_invitation(org_id: str, body: InvitationAccept, request: Request):
        user = require_authenticated(request)
        import hashlib
        import time
        invitation = Storage.find_invitation_by_token_hash(hashlib.sha256(body.token.encode()).hexdigest())
        if invitation is None or invitation[1] != org_id or invitation[7] is not None or invitation[8] is not None:
            raise HTTPException(status_code=404, detail="pending invitation not found")
        if invitation[6] <= int(time.time()):
            from ..audit import record
            record("invitation.expired", resource_type="invitation", resource_id=invitation[0], organization_id=org_id, metadata={"expires_at": invitation[6]})
            raise HTTPException(status_code=404, detail="invitation expired")
        if user.get("username", "").strip().lower() != invitation[2].strip().lower():
            raise HTTPException(status_code=403, detail="invitation email does not match authenticated user")
        details = Storage.accept_invitation(invitation[0])
        if details is None:
            raise HTTPException(status_code=404, detail="invitation is no longer valid")
        Storage.add_membership(user["user_id"], org_id, details["role"], details["team_id"], details["project_id"], status="active", invited_by=details["invited_by"])
        from ..audit import record
        record("invitation.accepted", actor_id=user["user_id"], resource_type="invitation", resource_id=invitation[0], organization_id=org_id)
        return {"accepted": True, "org_id": org_id, "team_id": details["team_id"], "project_id": details["project_id"]}

    @router.post("/{org_id}/invitations/claim")
    async def claim_invitation(org_id: str, body: InvitationClaim, request: Request):
        """Create an account and accept a valid invitation in one use.

        The invitation token is the email-verification proof. Delivery of the
        token must happen through a trusted email provider outside this API.
        """
        import hashlib
        import time
        from ..auth import create_user
        invitation = Storage.find_invitation_by_token_hash(hashlib.sha256(body.token.encode()).hexdigest())
        if invitation is None or invitation[1] != org_id or invitation[7] is not None or invitation[8] is not None:
            raise HTTPException(status_code=404, detail="invitation not found or already used")
        if invitation[6] <= int(time.time()):
            from ..audit import record
            record("invitation.expired", resource_type="invitation", resource_id=invitation[0], organization_id=org_id, metadata={"expires_at": invitation[6]})
            raise HTTPException(status_code=410, detail="invitation expired")
        if body.username.strip().lower() != invitation[2].strip().lower():
            raise HTTPException(status_code=403, detail="account identity does not match invitation")
        try:
            created = create_user(body.username.strip(), "viewer")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        details = Storage.accept_invitation(invitation[0])
        if details is None:
            raise HTTPException(status_code=409, detail="invitation was claimed concurrently")
        Storage.add_membership(created["user_id"], org_id, details["role"], details["team_id"], details["project_id"], status="active", invited_by=details["invited_by"])
        from ..audit import record
        record("invitation.claimed", actor_id=created["user_id"], resource_type="invitation", resource_id=invitation[0], organization_id=org_id)
        return {"user_id": created["user_id"], "username": created["username"], "api_key": created["api_key"], "organization_id": org_id, "role": details["role"]}

    @router.delete("/{org_id}/invitations/{invitation_id}")
    async def revoke_invitation(org_id: str, invitation_id: str, request: Request):
        require_org_permission(request, org_id, "memberships:manage")
        if not Storage.revoke_invitation(invitation_id):
            raise HTTPException(status_code=404, detail="invitation not found")
        from ..audit import record
        record("invitation.revoked", actor_id=request.state.user["user_id"], resource_type="invitation", resource_id=invitation_id, organization_id=org_id)
        return {"revoked": True, "invitation_id": invitation_id}

    @router.get("/{org_id}/memberships")
    async def list_memberships(org_id: str, request: Request):
        require_org_permission(request, org_id, "memberships:read")
        return [{"user_id": u, "org_id": o, "team_id": t, "project_id": p, "role": role, "created_at": created} for u, o, t, p, role, created in Storage.list_memberships(org_id=org_id)]

    @router.delete("/{org_id}/memberships/{user_id}")
    async def revoke_membership(org_id: str, user_id: str, request: Request, team_id: str = None, project_id: str = None):
        require_org_permission(request, org_id, "memberships:manage", team_id=team_id, project_id=project_id)
        if not Storage.set_membership_status(user_id, org_id, "revoked", team_id=team_id, project_id=project_id):
            raise HTTPException(status_code=404, detail="active membership not found")
        from ..audit import record
        record("membership.revoked", actor_id=request.state.user["user_id"], resource_type="membership", resource_id=user_id, organization_id=org_id, metadata={"team_id": team_id, "project_id": project_id})
        return {"revoked": True, "user_id": user_id, "org_id": org_id, "team_id": team_id, "project_id": project_id}

    return router
