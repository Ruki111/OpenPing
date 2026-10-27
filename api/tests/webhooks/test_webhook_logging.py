"""Ensure Meta's verification handshake cannot leak its token to access logs."""

import logging

from app.middlewares.access_logging import RedactQuerySecrets


def record(path):
    return logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0,
        '%s - "%s %s HTTP/%s" %d', ("127.0.0.1", "GET", path, "1.1", 200), None,
    )


redact = RedactQuerySecrets()
for name in ("hub.verify_token", "hub%2Everify_token", "hub_verify_token", "access_token", "token"):
    item = record(f"/webhooks/whatsapp?{name}=private-value&hub.challenge=123&hub.mode=subscribe")
    assert redact.filter(item)
    message = item.getMessage()
    assert "private-value" not in message
    assert "REDACTED" in message and "hub.challenge=123" in message
item = record("/health")
assert redact.filter(item) and item.args[2] == "/health"
item = logging.LogRecord("other", logging.INFO, "", 0, "ordinary message", (), None)
assert redact.filter(item)
print("Webhook access-log redaction: all checks passed")
