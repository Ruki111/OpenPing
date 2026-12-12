"""The spec SDKs are generated from: token routes only, unique names, bearer auth. No database.
Run: python -m tests.auth.test_openapi."""

from app.main import app


def run():
    spec = app.openapi()
    operations = {(method.upper(), path): op for path, ops in spec["paths"].items() for method, op in ops.items()}

    assert ("GET", "/contacts") in operations
    assert ("GET", "/auth/me") in operations
    for refused in [("POST", "/auth/login"), ("POST", "/auth/tokens"), ("POST", "/auth/change-password"),
                    ("POST", "/webhooks/whatsapp"), ("GET", "/health")]:
        assert refused not in operations, refused

    ids = [op["operationId"] for op in operations.values()]
    assert len(ids) == len(set(ids)), "route function names must be unique; SDK generators refuse repeats"
    assert operations[("GET", "/contacts")]["operationId"] == "list_contacts"

    assert spec["info"]["version"]
    assert spec["components"]["securitySchemes"]["PersonalAccessToken"] == {"type": "http", "scheme": "bearer"}
    assert spec["security"] == [{"PersonalAccessToken": []}]
    print(f"openapi: {len(operations)} operations, all checks passed")


if __name__ == "__main__":
    run()
