"""REST endpoints for templates and packages."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from studio.packages.internal.service import (
    ExportRequest,
    InstallationView,
    InstallRequest,
    PackageDetail,
    PackageService,
    PackageSummary,
    PublisherInput,
    PublisherView,
    UpdateRequest,
)
from studio.shared.errors import bad_request
from studio.shared.models import ApiModel
from studio.shared.packages import MAX_PACKAGE


class OwnKey(ApiModel):
    fingerprint: str | None


async def _content(request: Request) -> bytes:
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > MAX_PACKAGE:
            raise bad_request(f"A package may have at most {MAX_PACKAGE // 1024**2} MB.")
    return bytes(content)


def tenant_routes(router: APIRouter, packages: PackageService) -> None:
    @router.get("/packages")
    def list_packages() -> list[PackageSummary]:
        return packages.packages()

    @router.post("/packages", status_code=201)
    def upload_package(content: Annotated[bytes, Depends(_content)]) -> PackageDetail:
        """The raw content of a ``.studiopkg`` file from a trusted publisher."""
        return packages.upload(content)

    @router.post("/packages/create")
    def create_package(request: ExportRequest) -> Response:
        """A package from an automation and the workflows it calls, signed with the tenant's key."""
        name, content = packages.create(request)
        return Response(content, media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @router.get("/packages/own-key")
    def own_key() -> OwnKey:
        return OwnKey(fingerprint=packages.own_fingerprint())

    @router.get("/packages/{publisher}/{name}/{version}")
    def get_package(publisher: str, name: str, version: str) -> PackageDetail:
        return packages.detail(f"{publisher}/{name}", version)

    @router.delete("/packages/{publisher}/{name}/{version}", status_code=204)
    def delete_package(publisher: str, name: str, version: str) -> None:
        packages.delete(f"{publisher}/{name}", version)

    @router.post("/packages/{publisher}/{name}/{version}/installations", status_code=201)
    def install_package(publisher: str, name: str, version: str, request: InstallRequest) -> InstallationView:
        return packages.install(f"{publisher}/{name}", version, request)

    @router.get("/package-installations")
    def list_installations() -> list[InstallationView]:
        return packages.installations()

    @router.post("/package-installations/{installation_id}/update")
    def update_installation(installation_id: UUID, request: UpdateRequest) -> InstallationView:
        return packages.update(installation_id, request)

    @router.get("/trusted-publishers")
    def trusted_publishers() -> list[PublisherView]:
        return packages.publishers()

    @router.post("/trusted-publishers", status_code=201)
    def trust_publisher(request: PublisherInput) -> list[PublisherView]:
        return packages.trust(request)

    @router.delete("/trusted-publishers/{publisher_id}", status_code=204)
    def distrust_publisher(publisher_id: UUID) -> None:
        packages.distrust(publisher_id)
