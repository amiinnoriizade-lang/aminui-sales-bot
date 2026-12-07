# AMIN SALES API v1

The HTTP API is read-only in this release. It is intended for reporting and operational integrations; it cannot create orders, change accounts, approve payments, or modify VPN-UI Inbounds.

## Create and revoke an API key

1. Sign in to the AMIN SALES web admin as the main administrator.
2. Open **API** from the navigation menu.
3. Create a key name and select only the scopes required by the integration.
4. Copy the generated key from the one-time confirmation panel. The raw key is not stored and cannot be displayed again.
5. Revoke a key immediately from the same page if it is exposed or no longer needed.

API keys are stored as SHA-256 digests. Send them only over HTTPS in the `Authorization` header. Never put a key in a URL, query string, source repository, screenshot, or client-side browser code.

## Authentication

Every endpoint requires:

```http
Authorization: Bearer amin_<secret>
```

A missing, invalid, revoked, or insufficiently scoped key returns HTTP `401`.

## Endpoints

### `GET /api/v1/summary`

Required scope: `summary.read`

Returns customer count, active account count, order totals, paid/pending counts, and paid revenue in toman.

Example:

```bash
curl --fail-with-body \
  -H "Authorization: Bearer amin_REPLACE_WITH_YOUR_KEY" \
  https://sales.example.com/api/v1/summary
```

Example response:

```json
{
  "ok": true,
  "customers": 120,
  "active_accounts": 98,
  "orders": {
    "total": 240,
    "paid": 190,
    "pending": 12
  },
  "revenue_toman": 87500000
}
```

### `GET /api/v1/orders?limit=50`

Required scope: `orders.read`

Returns recent order records. The `limit` parameter is optional and is clamped to 1–100. The response includes order ID, Telegram customer ID, username, protocol, volume, duration, amount, status, and timestamps. Treat customer identifiers as personal data and restrict access accordingly.

### `GET /api/v1/inbounds`

Required scope: `inbounds.read`

Reads the current Inbound inventory from the configured VPN-UI API. Each item includes ID, protocol, port, remark, and enabled state. This is a read-only inventory endpoint, not a provisioning API.

If VPN-UI cannot be reached, the endpoint returns HTTP `503` and `status: "unknown"`; it does not report all Inbounds as down.

## Status codes

| HTTP | Meaning |
|---|---|
| 200 | Request completed |
| 400 | Invalid query parameter |
| 401 | Missing/invalid key or missing scope |
| 503 | VPN-UI API is unavailable for the Inbound endpoint |

## Security notes

- Use HTTPS and keep the web service behind the configured reverse proxy. Do not expose the internal Gunicorn port directly.
- Give each integration its own key and the minimum scopes it needs.
- Revoke compromised or unused keys; rotation means creating a replacement key and revoking the old one.
- API keys are read-only. There are no write endpoints in v1.
- API key creation and revocation are recorded in the web audit log.
- The API does not provide multi-panel or multi-server management; it reads the one VPN-UI instance configured for this AMIN SALES installation.
