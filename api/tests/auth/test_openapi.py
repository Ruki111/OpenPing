"""The spec SDKs are generated from: token routes only, unique names, bearer auth. No database.
Run: python -m tests.auth.test_openapi."""

from app.core import token_scopes
from app.main import app


def run():
    spec = app.openapi()
    operations = {(method.upper(), path): op for path, ops in spec["paths"].items() for method, op in ops.items()}

    assert ("GET", "/contacts") in operations
    assert ("GET", "/auth/me") in operations
    for refused in [("POST", "/auth/login"), ("POST", "/auth/tokens"), ("POST", "/auth/change-password"),
                    ("POST", "/webhooks/whatsapp"), ("GET", "/health"), ("DELETE", "/whatsapp/connection"), ("GET", "/flows")]:
        assert refused not in operations, refused

    # Every route a scope lists exists, and a new one is closed to tokens until a scope lists it.
    served = {token_scopes.needed(method, path) for method, path in operations}
    assert served == {token_scopes.ANY_TOKEN, *token_scopes.KEYS}, served
    assert len(operations) == len(token_scopes._routes), "a scope lists a route the API doesn't have"
    for new in ("/contacts/export", "/broadcasts/anything", "/contacts/{id}/new", "/brand-new"):
        assert token_scopes.needed("GET", new) is None, new

    ids = [op["operationId"] for op in operations.values()]
    assert len(ids) == len(set(ids)), "route function names must be unique; SDK generators refuse repeats"
    assert operations[("GET", "/contacts")]["operationId"] == "list_contacts"

    assert spec["info"]["version"]
    assert spec["components"]["securitySchemes"]["PersonalAccessToken"] == {"type": "http", "scheme": "bearer"}
    assert spec["security"] == [{"PersonalAccessToken": []}]
    print(f"openapi: {len(operations)} operations, all checks passed")


if __name__ == "__main__":
    run()
