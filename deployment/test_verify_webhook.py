"""Offline checks for the deployment verifier; never contacts a hostname."""

import contextlib
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

from verify_webhook import NoRedirect, verify


class Response:
    def __init__(self, status, body=b""):
        self.status, self.body = status, body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def read(self, _):
        return self.body


class VerifierTests(unittest.TestCase):
    url = "https://hooks.customer-company.com/webhooks/whatsapp"
    credentials = {"META_APP_SECRET": "test-secret-do-not-print", "META_WEBHOOK_VERIFY_TOKEN": "test-token-do-not-print"}

    def test_six_probes_are_inert_and_do_not_log_secrets(self):
        requests = []

        def open_request(request, timeout):
            requests.append(request)
            self.assertEqual(timeout, 20)
            if request.method == "GET":
                query = parse_qs(urlsplit(request.full_url).query)
                if query.get("hub.verify_token") != [self.credentials["META_WEBHOOK_VERIFY_TOKEN"]]:
                    return Response(403)
                if "hub.challenge" not in query:
                    return Response(400)
                return Response(200, query["hub.challenge"][0].encode())
            payload = json.loads(request.data)
            self.assertEqual(payload["object"], "openping_webhook_probe")
            self.assertNotIn("entry", payload)
            signature = {k.lower(): v for k, v in request.headers.items()}.get("x-hub-signature-256")
            return Response(200 if signature and signature != "sha256=" + "0" * 64 else 401)

        output = io.StringIO()
        with patch.dict("os.environ", self.credentials), patch("verify_webhook.build_opener") as opener, contextlib.redirect_stdout(output):
            opener.return_value.open.side_effect = open_request
            self.assertEqual(verify(self.url), 0)
        self.assertEqual(len(requests), 6)
        for secret in self.credentials.values():
            self.assertNotIn(secret, output.getvalue())

    def test_incorrect_challenge_fails(self):
        output = io.StringIO()
        with patch.dict("os.environ", self.credentials), patch("verify_webhook.build_opener") as opener, contextlib.redirect_stdout(output):
            opener.return_value.open.return_value = Response(200, b"wrong challenge")
            self.assertEqual(verify(self.url), 1)
        self.assertIn("FAIL TLS and exact GET challenge", output.getvalue())

    def test_network_exception_does_not_leak_secret_url(self):
        output = io.StringIO()
        with patch.dict("os.environ", self.credentials), patch("verify_webhook.build_opener") as opener, contextlib.redirect_stdout(output):
            opener.return_value.open.side_effect = URLError("https://unsafe.invalid/?hub.verify_token=test-token-do-not-print")
            self.assertEqual(verify(self.url), 1)
        self.assertNotIn("test-token-do-not-print", output.getvalue())
        self.assertIn("URLError", output.getvalue())

    def test_rejects_nonproduction_urls_before_network(self):
        for url in (
            "http://hooks.customer-company.com/webhooks/whatsapp",
            "https://127.0.0.1/webhooks/whatsapp",
            "https://localhost/webhooks/whatsapp",
            "https://hooks.example.com/webhooks/whatsapp",
            "https://name.ngrok-free.dev/webhooks/whatsapp",
            "https://hooks.customer-company.com/webhooks/whatsapp/",
            "https://user:password@hooks.customer-company.com/webhooks/whatsapp",
            self.url + "?token=unsafe",
        ):
            with self.subTest(url=url), patch("verify_webhook.build_opener") as opener:
                with self.assertRaises(ValueError):
                    verify(url)
                opener.assert_not_called()

    def test_requires_credentials_before_network(self):
        with patch.dict("os.environ", {}, clear=True), patch("verify_webhook.build_opener") as opener:
            with self.assertRaises(ValueError):
                verify(self.url)
            opener.assert_not_called()

    def test_does_not_follow_redirects_with_verification_token(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, None, None, "https://other.invalid"))


if __name__ == "__main__":
    unittest.main()
