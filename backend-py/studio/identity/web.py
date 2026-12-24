"""REST endpoints of the identity module."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import AwareDatetime, Field

from studio.identity.api import CurrentUserProvider
from studio.identity.internal.access import AccessControlService
from studio.identity.internal.administration import (
    AssignmentView,
    GroupMemberView,
    GroupService,
    GroupView,
    MemberService,
    MemberView,
    OrganizationView,
    PermissionView,
    RoleService,
    RoleView,
    TenantAdministration,
    TenantView,
)
from studio.identity.internal.reviews import AccessReviewService, ReviewDetail, ReviewView
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.models import ApiModel, Email, NotBlank, Page, Timestamp

Name100 = Annotated[NotBlank, Field(max_length=100)]
Name200 = Annotated[NotBlank, Field(max_length=200)]
Text500 = Annotated[str, Field(max_length=500)]
Email254 = Annotated[Email, Field(max_length=254)]
Slug = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")]
Permissions = Annotated[list[str], Field(min_length=1)]


class TenantSummary(ApiModel):
    id: UUID
    name: str
    slug: str
    status: str
    organization_name: str


class MeResponse(ApiModel):
    id: UUID
    email: str
    display_name: str
    platform_admin: bool
    last_sign_in_at: Timestamp | None
    tenants: list[TenantSummary]


class AccessResponse(ApiModel):
    tenant_id: UUID
    tenant_wide: list[str]
    workspaces: dict[UUID, list[str]]


class CreateOrganizationRequest(ApiModel):
    name: Name200
    slug: Slug


class CreateTenantRequest(ApiModel):
    organization_id: UUID
    name: Name200
    slug: Slug
    initial_admin_email: Email254
    initial_admin_display_name: Name200


class UpdateTenantStatusRequest(ApiModel):
    status: Literal["ACTIVE", "SUSPENDED"]
    version: int


class AddMemberRequest(ApiModel):
    email: Email254
    display_name: Name200


class UpdateMemberRequest(ApiModel):
    status: Literal["ACTIVE", "DISABLED"]


class CreateGroupRequest(ApiModel):
    name: Name100
    description: Text500 | None = None


class CreateRoleRequest(ApiModel):
    name: Name100
    description: Text500 | None = None
    permissions: Permissions


class UpdateRoleRequest(CreateRoleRequest):
    version: int


class AssignRoleRequest(ApiModel):
    role_id: UUID
    user_id: UUID | None = None
    group_id: UUID | None = None
    workspace_id: UUID | None = None


class BeginReviewRequest(ApiModel):
    name: Name100
    due_at: AwareDatetime


class ReviewDecisionRequest(ApiModel):
    item_ids: Annotated[list[UUID], Field(min_length=1, max_length=1000)]
    decision: Literal["KEEP", "REVOKE"]
    comment: Text500 = ""


def platform_routes(router: APIRouter, db: Database, current_user: CurrentUserProvider,
                    administration: TenantAdministration) -> None:
    @router.get("/me")
    def me() -> MeResponse:
        """The signed-in user's profile and tenants."""
        user = current_user.get()
        with db.tx(readonly=True):
            tenants = db.all("""
                select t.id, t.name, t.slug, t.status, o.name as organization_name
                  from tenant_membership m
                  join tenant t on t.id = m.tenant_id
                  join organization o on o.id = t.organization_id
                 where m.user_id = :u and m.status = 'ACTIVE'
                 order by t.name""", u=user.id)
            last_sign_in = db.scalar("select last_sign_in_at from app_user where id = :u", u=user.id)
        return MeResponse(id=user.id, email=user.email, display_name=user.display_name,
                          platform_admin=user.platform_admin, last_sign_in_at=last_sign_in,
                          tenants=[TenantSummary(**t) for t in tenants])

    @router.get("/platform/organizations")
    def organizations() -> list[OrganizationView]:
        return administration.organizations()

    @router.post("/platform/organizations", status_code=201)
    def create_organization(request: CreateOrganizationRequest) -> OrganizationView:
        return administration.create_organization(request.name, request.slug)

    @router.get("/platform/tenants")
    def tenants() -> list[TenantView]:
        return administration.tenants()

    @router.post("/platform/tenants", status_code=201)
    def create_tenant(request: CreateTenantRequest) -> TenantView:
        return administration.create_tenant(request.organization_id, request.name, request.slug,
                                            request.initial_admin_email, request.initial_admin_display_name)

    @router.patch("/platform/tenants/{tenant_id}")
    def update_tenant_status(tenant_id: UUID, request: UpdateTenantStatusRequest) -> TenantView:
        return administration.set_tenant_status(tenant_id, request.status, request.version)


def tenant_routes(router: APIRouter, access: AccessControlService, members: MemberService, groups: GroupService,
                  roles: RoleService) -> None:
    @router.get("/me/access")
    def my_access() -> AccessResponse:
        """The signed-in user's effective permissions, for hiding what they cannot use."""
        effective = access.effective()
        return AccessResponse(tenant_id=TenantContext.require(), tenant_wide=sorted(effective.tenant_wide),
                              workspaces={w: sorted(codes) for w, codes in effective.by_workspace.items()})

    @router.get("/members")
    def list_members(q: str | None = None, page: int = 0, size: int = 50) -> Page[MemberView]:
        return members.list(q, page, size)

    @router.post("/members", status_code=201)
    def add_member(request: AddMemberRequest) -> MemberView:
        return members.add(request.email, request.display_name)

    @router.patch("/members/{user_id}")
    def update_member(user_id: UUID, request: UpdateMemberRequest) -> MemberView:
        return members.set_status(user_id, request.status)

    @router.get("/groups")
    def list_groups() -> list[GroupView]:
        return groups.groups()

    @router.post("/groups", status_code=201)
    def create_group(request: CreateGroupRequest) -> GroupView:
        return groups.create(request.name, request.description)

    @router.delete("/groups/{group_id}", status_code=204)
    def delete_group(group_id: UUID) -> None:
        groups.delete(group_id)

    @router.get("/groups/{group_id}/members")
    def group_members(group_id: UUID) -> list[GroupMemberView]:
        return groups.members(group_id)

    @router.put("/groups/{group_id}/members/{user_id}", status_code=204)
    def add_group_member(group_id: UUID, user_id: UUID) -> None:
        groups.add_member(group_id, user_id)

    @router.delete("/groups/{group_id}/members/{user_id}", status_code=204)
    def remove_group_member(group_id: UUID, user_id: UUID) -> None:
        groups.remove_member(group_id, user_id)

    @router.get("/permissions")
    def permissions() -> list[PermissionView]:
        return roles.permission_catalog()

    @router.get("/roles")
    def list_roles() -> list[RoleView]:
        return roles.roles()

    @router.post("/roles", status_code=201)
    def create_role(request: CreateRoleRequest) -> RoleView:
        return roles.create(request.name, request.description, request.permissions)

    @router.put("/roles/{role_id}")
    def update_role(role_id: UUID, request: UpdateRoleRequest) -> RoleView:
        return roles.update(role_id, request.name, request.description, request.permissions, request.version)

    @router.delete("/roles/{role_id}", status_code=204)
    def delete_role(role_id: UUID) -> None:
        roles.delete(role_id)

    @router.get("/role-assignments")
    def assignments() -> list[AssignmentView]:
        return roles.assignments()

    @router.post("/role-assignments", status_code=201)
    def assign(request: AssignRoleRequest) -> AssignmentView:
        return roles.assign(request.role_id, request.user_id, request.group_id, request.workspace_id)

    @router.delete("/role-assignments/{assignment_id}", status_code=204)
    def unassign(assignment_id: UUID) -> None:
        roles.unassign(assignment_id)


def review_routes(router: APIRouter, reviews: AccessReviewService) -> None:
    @router.get("/access-reviews")
    def list_access_reviews() -> list[ReviewView]:
        return reviews.reviews()

    @router.post("/access-reviews", status_code=201)
    def begin_access_review(request: BeginReviewRequest) -> ReviewDetail:
        return reviews.begin(request.name, request.due_at)

    @router.get("/access-reviews/{review_id}")
    def get_access_review(review_id: UUID) -> ReviewDetail:
        return reviews.get(review_id)

    @router.post("/access-reviews/{review_id}/decisions")
    def decide_access_review(review_id: UUID, request: ReviewDecisionRequest) -> ReviewDetail:
        return reviews.decide(review_id, request.item_ids, request.decision == "KEEP", request.comment)

    @router.post("/access-reviews/{review_id}/completion")
    def complete_access_review(review_id: UUID) -> ReviewDetail:
        """Removes the role assignments that were decided to be removed."""
        return reviews.complete(review_id)

    @router.post("/access-reviews/{review_id}/cancel")
    def cancel_access_review(review_id: UUID) -> ReviewDetail:
        return reviews.cancel(review_id)
