"""REST endpoints for documents and kinds of documents."""

from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from studio.documents.internal.documents import (
    MAX_BYTES,
    DocumentComparison,
    DocumentDetail,
    DocumentService,
    DocumentView,
)
from studio.documents.internal.kinds import KindAccuracy, KindInput, KindService, KindUpdate, KindView
from studio.shared.errors import bad_request
from studio.shared.models import Page


async def _file(request: Request) -> bytes:
    """The raw body, refused as soon as it is too large."""
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > MAX_BYTES:
            raise bad_request(f"A document may have at most {MAX_BYTES // 1024 // 1024} MB.")
    return bytes(content)


def tenant_routes(router: APIRouter, documents: DocumentService, kinds: KindService) -> None:
    @router.get("/documents")
    def list_documents(workspaceId: UUID | None = None, status: str | None = None, typeKey: str | None = None,
                       page: int = 0, size: int = 50) -> Page[DocumentView]:
        return documents.documents(workspaceId, status, typeKey, page, size)

    @router.post("/documents", status_code=201)
    def upload_document(workspaceId: UUID, name: str, content: Annotated[bytes, Depends(_file)]) -> DocumentView:
        """The body is the file itself. Its type is taken from its content, not from its name."""
        return documents.upload(workspaceId, name, content)

    @router.get("/documents/{document_id}")
    def get_document(document_id: UUID) -> DocumentDetail:
        return documents.get(document_id)

    @router.get("/documents/{document_id}/file")
    def get_file(document_id: UUID) -> Response:
        found = documents.file(document_id)
        # Never shown inside the application: a file from outside must not run in its origin.
        return Response(found["content"], media_type="application/octet-stream", headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(found['name'], safe='')}"})

    @router.delete("/documents/{document_id}", status_code=204)
    def delete_document(document_id: UUID) -> None:
        documents.delete(document_id)

    @router.get("/documents/{document_id}/comparison/{other_id}")
    def compare_documents(document_id: UUID, other_id: UUID) -> DocumentComparison:
        return documents.compare(document_id, other_id)

    @router.get("/document-types")
    def list_kinds() -> list[KindView]:
        return kinds.all()

    @router.post("/document-types", status_code=201)
    def create_kind(request: KindInput) -> KindView:
        return kinds.create(request)

    @router.get("/document-types/{kind_id}")
    def get_kind(kind_id: UUID) -> KindView:
        return kinds.get(kind_id)

    @router.patch("/document-types/{kind_id}")
    def update_kind(kind_id: UUID, request: KindUpdate) -> KindView:
        return kinds.update(kind_id, request.kind, request.version)

    @router.delete("/document-types/{kind_id}", status_code=204)
    def delete_kind(kind_id: UUID) -> None:
        kinds.delete(kind_id)

    @router.get("/document-types/{kind_id}/accuracy")
    def kind_accuracy(kind_id: UUID) -> KindAccuracy:
        return kinds.accuracy(kind_id)
