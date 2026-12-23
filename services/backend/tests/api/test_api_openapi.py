from collections import Counter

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
