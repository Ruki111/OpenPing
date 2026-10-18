"""Verify a deployed HTTPS callback without sending messages or applying events.

Read META_APP_SECRET and META_WEBHOOK_VERIFY_TOKEN from the environment.
Never prints secrets, callback query strings, or provider payload contents.
"""

import argparse
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def verify(url: str) -> int:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Use an HTTPS URL with a public hostname and no embedded credentials")
    if parsed.path != "/webhooks/whatsapp" or parsed.query or parsed.fragment:
        raise ValueError("Use the exact /webhooks/whatsapp path without a query or fragment")
    try:
        ipaddress.ip_address(parsed.hostname)
    except ValueError:
        pass
    else:
        raise ValueError("Use the production DNS hostname, not an IP address")
    if parsed.hostname in {"localhost", "example.com", "example.net", "example.org"} or parsed.hostname.endswith((".localhost", ".local", ".internal", ".test", ".invalid", ".example", ".ngrok-free.dev", ".ngrok-free.app", ".trycloudflare.com", ".example.com", ".example.net", ".example.org")):
        raise ValueError("Use the real production hostname rather than a temporary tunnel or example")

    secret = os.environ.get("META_APP_SECRET", "")
    token = os.environ.get("META_WEBHOOK_VERIFY_TOKEN", "")
    if not secret or not token:
        raise ValueError("Set META_APP_SECRET and META_WEBHOOK_VERIFY_TOKEN")

    # Default TLS validation is mandatory; redirects are errors so credentials
    # cannot be forwarded to an unintended callback URL.
    opener = build_opener(NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))

    def request(method, query=None, body=None, headers=None):
        target = url + ("?" + urlencode(query) if query else "")
        req = Request(target, data=body, headers=headers or {}, method=method)
        try:
            with opener.open(req, timeout=20) as response:
                return response.status, response.read(8192)
        except HTTPError as error:
            return error.code, b""

    challenge = secrets.token_hex(16)
    base_query = {"hub.mode": "subscribe", "hub.verify_token": token}
    raw = json.dumps({"object": "openping_webhook_probe", "nonce": secrets.token_hex(16)}).encode()
    digest = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    probes = [
        ("TLS and exact GET challenge", "GET", {**base_query, "hub.challenge": challenge}, None, None, 200, challenge.encode()),
        ("wrong GET token rejected", "GET", {**base_query, "hub.verify_token": secrets.token_hex(32), "hub.challenge": challenge}, None, None, 403, None),
        ("missing GET challenge rejected", "GET", base_query, None, None, 400, None),
        ("signed inert callback accepted", "POST", None, raw, {"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=" + digest}, 200, None),
        ("invalid POST signature rejected", "POST", None, raw, {"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=" + "0" * 64}, 401, None),
        ("unsigned POST rejected", "POST", None, raw, {"Content-Type": "application/json"}, 401, None),
    ]
    failures = 0
    for label, method, query, body, headers, expected, expected_body in probes:
        try:
            code, received = request(method, query, body, headers)
            ok = code == expected and (expected_body is None or received == expected_body)
            print(f"{'PASS' if ok else 'FAIL'} {label}: HTTP {code}")
        except (URLError, TimeoutError, OSError) as error:
            ok = False
            # Exceptions can embed URLs containing the verify token: type only.
            print(f"FAIL {label}: {type(error).__name__}")
        failures += not ok
    return int(failures > 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    try:
        raise SystemExit(verify(parser.parse_args().url))
    except ValueError as error:
        parser.error(str(error))
