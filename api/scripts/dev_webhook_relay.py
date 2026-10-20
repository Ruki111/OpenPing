"""Local tunnel target that exposes only the signed WhatsApp webhook.

    python api/scripts/dev_webhook_relay.py
    ngrok http http://127.0.0.1:18080 --inspect=false

Keep request inspection disabled: the verification handshake contains a secret.
"""

from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


class WebhookRelay(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # The backend logs status codes with query credentials redacted.
        pass

    def forward(self):
        if urlsplit(self.path).path != "/webhooks/whatsapp":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return
        if not 0 <= length <= 1048576:
            self.send_error(413)
            return
        body = self.rfile.read(length) if length else None
        headers = {
            key: value for key, value in self.headers.items()
            if key.lower() in {"content-type", "x-hub-signature-256", "user-agent"}
        }
        upstream = HTTPConnection("127.0.0.1", 8000, timeout=20)
        try:
            upstream.request(self.command, self.path, body=body, headers=headers)
            response = upstream.getresponse()
            content = response.read()
        except OSError:
            self.send_error(502)
            return
        finally:
            upstream.close()
        self.send_response(response.status)
        self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    do_GET = forward
    do_POST = forward


if __name__ == "__main__":
    print("Webhook relay listening on 127.0.0.1:18080", flush=True)
    ThreadingHTTPServer(("127.0.0.1", 18080), WebhookRelay).serve_forever()
