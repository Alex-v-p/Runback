from collections import Counter

from fastapi import APIRouter, Response

from runback import features
from runback.api.app import create_app, openapi_document


def test_operation_ids_are_unique():
    paths = openapi_document(create_app())["paths"]
    operation_ids = Counter(
        operation["operationId"] for operations in paths.values() for operation in operations.values()
    )

    assert [name for name, count in operation_ids.items() if count > 1] == []


def test_failures_are_described_as_problems():
    operation = openapi_document(create_app())["paths"]["/api/health"]["get"]

    assert list(operation["responses"]["default"]["content"]) == ["application/problem+json"]


def test_failures_of_a_route_that_returns_an_image_are_problems_too(monkeypatch):
    class WebpResponse(Response):
        media_type = "image/webp"

    router = APIRouter()

    @router.get("/test-image", response_class=WebpResponse)
    def image() -> WebpResponse:
        return WebpResponse(b"")

    monkeypatch.setattr("runback.api.app.ROUTERS", [*features.ROUTERS, router])
    responses = openapi_document(create_app())["paths"]["/api/test-image"]["get"]["responses"]

    assert responses["default"]["content"] == {
        "application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}
    }
    assert list(responses["200"]["content"]) == ["image/webp"]
