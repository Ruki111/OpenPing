# Stable HTTPS webhook deployment

This is a Linux-server deployment for OpenPing's webhook callback. Caddy
terminates HTTPS, obtains/renews certificates, and forwards the exact callback
path to the API bound to host loopback. Only the callback and `/health` are
public on this hostname. No tunnel is involved.

**Current status:** configuration prepared and locally validated. Production
cutover still requires the chosen domain, a reachable server, DNS access, the
existing operational database, and the app's existing credentials. The SSH
alias available during this work (`hetzner-app`) timed out. No public endpoint
or Meta subscription was changed.

## Deployment files

- [compose.webhook.yml](compose.webhook.yml): production service commands,
  automatic restart, health checks, single API worker, existing database, and
  the RabbitMQ broadcast queue (pinned 4.3.6, loopback-only ports, persistent
  volume), and ClickHouse for message history (pinned 26.3 LTS, loopback-only
  HTTP port, persistent volume).
- [Caddyfile](Caddyfile): automatic HTTPS, exact callback routing, 4 MB body
  limit, 60-second upstream response-header timeout, no HTTP access logging.
- [.env.example](.env.example): deployment-specific environment template.
- [verify_webhook.py](verify_webhook.py): six public-endpoint checks with
  normal certificate verification and no redirects or real messaging events.

Caddy is pinned to version 2.11.7 and the image digest validated for this work.
Its certificate/configuration data persists in named volumes. The API uses the
existing backend Dockerfile with a production command: no hot reload, no
development source mount, one worker, and a loopback listener.

## 1. Choose the host, hostname, and existing database

Use an owned hostname such as `hooks.your-domain.com`. Point its A record at
the server; publish an AAAA record only if IPv6 reaches that same deployment.
Allow public TCP 80 and 443 for HTTPS/certificate validation and protect SSH
using the server's existing administration policy.

This configuration owns ports 80/443 on the Linux host. If an existing
production proxy already owns those ports, integrate the callback route into
that proxy instead of starting a competing listener. Do not stop unrelated
services to make room.

Use the **existing operational PostgreSQL database and provider credentials**.
An empty replacement database cannot associate old provider IDs with existing
broadcast recipients. This Compose file deliberately does not create a new
database or migrate/delete existing data.

Host networking allows a database at `127.0.0.1:5432` on the server to remain
reachable. For a remote/private database, supply its actual connection URL and
applicable transport settings. The API listens on loopback; it has no public
Docker port mapping.

## 2. Prepare configuration on the server

Copy this repository to the chosen server and, from its root:

```bash
cp deployment/.env.example deployment/.env.production
chmod 600 deployment/.env.production
```

Replace **every** example/`REPLACE_...` value with the server's intended values.
The populated file is ignored by Git. Keep the existing Meta app secret and
verification token when moving an existing callback. Do not paste credentials
into documentation, command arguments, or public logs.

Set the Graph API version deliberately to a supported version validated for
the existing integration; the example's version is not a recommendation to
change an existing app's version during callback migration.

Set `RABBITMQ_PASSWORD` to a URL-safe random value (`openssl rand -hex 24`).
It is inserted into the API's `amqp://` URL unescaped. RabbitMQ's ports bind to
`127.0.0.1` only. For the management UI, open an SSH tunnel:
`ssh -L 15672:127.0.0.1:15672 <server>`. Don't publish the port.

Set `CLICKHOUSE_PASSWORD` the same way; it goes into the API's `http://` URL
unescaped. ClickHouse's HTTP port 8123 binds to `127.0.0.1` only. Query it
from the server with `docker compose ... exec clickhouse clickhouse-client`.

Production defaults require email verification configuration. Preserve the
existing SMTP/frontend settings. If the installation deliberately disables
email verification, set `EMAIL_VERIFICATION_REQUIRED=false` explicitly rather
than leaving incomplete SMTP settings.

Docker Compose loads `.env.production` into the API, forces `APP_ENV=production`
and `META_CREDENTIALS_SOURCE=environment`, and derives `PUBLIC_API_URL` from
`WEBHOOK_HOST`. All replicas receiving callbacks must use the same intended
app secret/token. The API startup validates provider asset access using
read-only Graph operations.

## 3. Validate before starting services

```bash
docker compose --env-file deployment/.env.production \
  -f deployment/compose.webhook.yml config --quiet

docker compose --env-file deployment/.env.production \
  -f deployment/compose.webhook.yml run --rm --no-deps caddy \
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
```

Validation does not publish a callback, prove DNS ownership, or establish that
the database/provider credentials are correct. Confirm those values before
starting the API against the operational database.

## 4. Start the chosen deployment

If moving the API too, drain/pause outgoing work and stop the previous API
instance through its existing deployment process before starting its replacement.
The API lifespan starts the broadcast worker, so two instances can otherwise
process different campaigns for the same sender. Keep the database intact.

```bash
docker compose --env-file deployment/.env.production \
  -f deployment/compose.webhook.yml up -d --build

docker compose --env-file deployment/.env.production \
  -f deployment/compose.webhook.yml ps
```

If the current production API is already correctly configured and should stay
running, set `API_PORT` to its loopback port and start **only** the edge proxy:

```bash
docker compose --env-file deployment/.env.production \
  -f deployment/compose.webhook.yml up -d --no-deps caddy
```

In that mode, configure the existing API's `PUBLIC_API_URL` and production
settings through its own deployment, not by starting another API worker.

Caddy's automatic HTTPS requires the real hostname to resolve correctly and
the certificate-validation ports to reach this server. Keep the named Caddy
volumes during updates so certificates/account state persist.

## 5. Verify the real public endpoint before changing Meta

On a trusted administration machine, export the existing app secret and verify
token using your normal secret-loading mechanism. Then:

```bash
python3 deployment/verify_webhook.py \
  --url https://hooks.your-domain.com/webhooks/whatsapp
```

All six probes must pass:

1. Trusted TLS and exact plain-text challenge response.
2. Incorrect GET token rejected with 403.
3. Missing GET challenge rejected with 400.
4. Correctly signed **inert** callback acknowledged with 200.
5. Incorrect POST signature rejected with 401.
6. Unsigned POST rejected with 401.

The inert payload has a non-WhatsApp object type; it does not contain message
events and the receiver returns before domain updates. The verifier does not
send a WhatsApp message, alter subscriptions, or print credentials. It refuses
temporary/example URLs, does not follow redirects, and does not disable TLS
certificate checks.

These probes validate HTTPS/routing/authentication. A successful inert probe
does not replace database-backed event tests or prove real Meta delivery.

## 6. Cut over Meta's callback

In the correct Meta app dashboard, set:

```text
Callback URL: https://hooks.your-domain.com/webhooks/whatsapp
Verify token: the existing configured verification token
```

Preserve required field subscriptions, including `messages` and the template
fields OpenPing uses. Check the app's WABA subscription and any phone/WABA
callback overrides before changing routing. Template/account events can still
use the app default URL when message callbacks have an override.

Do not casually resubscribe a WABA to troubleshoot routing: a plain subscription
POST can clear a WABA callback override. The [integration guide](../docs/Messaging/whatsapp-webhooks.md)
documents the distinction.

After dashboard verification, confirm a real provider event is processed and
stored using an explicitly authorized test number/workflow. Check a signed
message status plus a relevant template/inbound event for the installed scope.
Avoid generating fabricated delivery receipts for production message IDs.

Only after public verification and real callback persistence succeed should
the production-webhook checklist item be marked complete. Keep the old
callback available during the planned cutover as appropriate; verify where
retries arrive rather than assuming they transfer automatically.

## 7. Operation and rollback

- Caddy maintains public certificates automatically while its persistent data
  and DNS/port reachability remain available.
- Compose restarts stopped/crashed services under `unless-stopped`.
- Monitor `/health`, certificate validity, callback status/latency, signature
  failures, database failures, and stale/unmatched receipts.
- Uvicorn redacts verification-token query parameters. Do not enable tunnel or
  proxy request-body/query inspection that bypasses that protection.
- If a cutover fails, restore the prior verified callback/override and the prior
  API service configuration. Preserve database and certificate volumes.
- Broadcasts run through RabbitMQ: one queue per sending number,
  `send.<phone_number_id>`, plus `send.dead` for unreadable jobs. Monitor queue
  depth and consumer count (`docker compose ... exec rabbitmq rabbitmqctl
  list_queues name messages consumers`). Every sending number with active
  broadcasts should show one consumer.
- PostgreSQL holds all broadcast state, so a lost or wiped RabbitMQ loses no
  broadcasts: the scheduler republishes every due one within 15 minutes.
  Preserve the `rabbitmq_data` volume anyway.
- Deploys are safe mid-broadcast. On SIGTERM the API hands a running broadcast
  back within `stop_grace_period`, and the next start resumes it at once. A
  hard kill is recovered after the 60-second lease.
- Message history goes to ClickHouse ([decision record](../docs/Messaging/clickhouse-decision.md)).
  Preserve the `clickhouse_data` volume: history for broadcasts already
  closed out exists only there. Watch the relay on the server with
  `curl -s 127.0.0.1:8000/health/analytics` (not routed by Caddy); alert when
  `last_success_seconds` or `oldest_pending_seconds` exceeds 300.

The application still lacks a general durable raw-webhook inbox. A completely
missed event that Meta no longer retries cannot be reconstructed from the
inert verifier. The [reliability report](../docs/Messaging/webhook-reliability.md)
records the tested behaviors and remaining limits.

## Official references

- [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)
- [Caddy request-body limits](https://caddyserver.com/docs/caddyfile/directives/request_body)
- [Caddy reverse proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)
- [Meta webhook endpoint setup](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint)
