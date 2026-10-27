"""Keep webhook handshake credentials out of Uvicorn's request logs."""

import logging
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


class RedactQuerySecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn's access record is (client, method, path, version, status).
        if not isinstance(record.args, tuple) or len(record.args) != 5:
            return True
        path = record.args[2]
        if not isinstance(path, str) or "?" not in path:
            return True
        parts = urlsplit(path)
        parameters = parse_qsl(parts.query, keep_blank_values=True)
        sensitive = {"hub.verify_token", "hub_verify_token", "access_token", "token"}
        if any(key.lower() in sensitive for key, _ in parameters):
            query = urlencode([
                (key, "REDACTED" if key.lower() in sensitive else value)
                for key, value in parameters
            ])
            clean = urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
            record.args = (*record.args[:2], clean, *record.args[3:])
        return True
