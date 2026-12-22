"""REST endpoints for credentials. No endpoint returns a value."""

from uuid import UUID

from fastapi import APIRouter

from studio.secrets.internal.credentials import (
    CredentialInput,
    CredentialService,
    CredentialUpdate,
    CredentialView,
    RotateRequest,
    StoreStatus,
)


def tenant_routes(router: APIRouter, credentials: CredentialService) -> None:
    @router.get("/credential-store")
    def credential_store() -> StoreStatus:
        return credentials.status()

    @router.get("/credentials")
    def list_credentials() -> list[CredentialView]:
        return credentials.credentials()

    @router.post("/credentials", status_code=201)
    def create_credential(request: CredentialInput) -> CredentialView:
        return credentials.create(request)

    @router.get("/credentials/{credential_id}")
    def get_credential(credential_id: UUID) -> CredentialView:
        return credentials.get(credential_id)

    @router.patch("/credentials/{credential_id}")
    def update_credential(credential_id: UUID, request: CredentialUpdate) -> CredentialView:
        return credentials.update(credential_id, request)

    @router.post("/credentials/{credential_id}/rotate")
    def rotate_credential(credential_id: UUID, request: RotateRequest) -> CredentialView:
        return credentials.rotate(credential_id, request)

    @router.delete("/credentials/{credential_id}", status_code=204)
    def delete_credential(credential_id: UUID) -> None:
        credentials.delete(credential_id)
