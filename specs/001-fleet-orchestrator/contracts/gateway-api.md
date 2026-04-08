# Gateway API Contract: Fleet → n8n Interface (Inbound)

**Phase**: 1 — Design & Contracts
**Branch**: `001-fleet-orchestrator`
**Date**: 2026-04-08

All requests must include the API key header. All responses are JSON.

---

## Authentication

All endpoints require:
```
X-API-Key: <static-secret>
```
or
```
Authorization: Bearer <static-secret>
```
Missing or invalid key → `401 Unauthorized` before any processing.

---

## Base URL

`http://<host>:8000`

---

## 1. Submit Outbound Action

**FR-001, FR-002**

```
POST /v1/action
```

### Request

```json
{
  "account_id": 42,
  "action": "send_message",
  "payload": {
    "recipient_username": "someuser",
    "text": "Hello from fleet",
    "reply_to_msg_id": null
  },
  "webhook_url": "https://n8n.example.com/webhook/abc123",
  "priority": 5
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `account_id` | integer | yes | Target fleet account |
| `action` | string | yes | `send_message` \| `join_group` \| `react` \| `resolve_username` |
| `payload` | object | yes | Action-specific parameters (see below) |
| `webhook_url` | string | yes | n8n webhook to receive async result |
| `priority` | integer | no | 1–10, default 5 (lower = higher priority) |

**Payload schemas by action**:

```json
// send_message
{"recipient_username": "string", "text": "string", "reply_to_msg_id": "integer|null"}

// join_group
{"target": "string"}

// react
{"peer": "string", "message_id": "integer", "reaction": "string"}

// resolve_username
{"username": "string"}
```

### Response: 202 Accepted

```json
{
  "task_id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "status": "queued",
  "account_id": 42
}
```

### Response: 400 Bad Request

```json
{
  "error": "validation_error",
  "detail": "payload.recipient_username is required for send_message"
}
```

### Response: 409 Conflict (geo-mismatch, immediate reject)

```json
{
  "error": "geo_mismatch",
  "detail": "Phone country RU does not match proxy country US",
  "account_id": 42
}
```

### Response: 401 Unauthorized

```json
{"error": "unauthorized", "detail": "Invalid or missing API key"}
```

---

## 2. Account Onboarding

**FR-006, FR-007, Story 3**

```
POST /v1/accounts
```

### Request

```json
{
  "phone": "+79001234567",
  "session_string": "BQABAAEAv...",
  "proxy_url": "socks5://user:pass@1.2.3.4:1080",
  "use_case": "cold_dm",
  "work_start": 8,
  "work_end": 22
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `phone` | string | yes | E.164 format |
| `session_string` | string | yes | kurigram session string |
| `proxy_url` | string | yes | socks5://... URL |
| `use_case` | string | yes | `reactions` \| `join_groups` \| `cold_dm` \| `inviting` |
| `work_start` | integer | no | Hour 0–23, default 8 |
| `work_end` | integer | no | Hour 0–23, default 22 |

### Response: 201 Created

```json
{
  "account_id": 101,
  "phone_country": "RU",
  "proxy_country": "RU",
  "geo_status": "OK",
  "device_fingerprint": {
    "device_model": "Samsung SM-A556B",
    "system_version": "SDK 34",
    "app_version": "12.6.1 (6653)"
  },
  "warmup_tier": "fresh",
  "status": "warmup"
}
```

### Response: 422 Unprocessable Entity (geo-mismatch)

```json
{
  "error": "geo_mismatch",
  "detail": "Phone country RU does not match proxy country US. Account not created."
}
```

---

## 3. Reassign Account Proxy

**FR-007, FR-008**

```
PUT /v1/accounts/{account_id}/proxy
```

### Request

```json
{
  "proxy_url": "socks5://user:pass@5.6.7.8:1080"
}
```

### Response: 200 OK

```json
{
  "account_id": 42,
  "proxy_country": "RU",
  "geo_status": "OK",
  "status": "active"
}
```

### Response: 422 Unprocessable Entity

```json
{
  "error": "geo_mismatch",
  "detail": "Proxy country DE does not match account phone country RU"
}
```

---

## 4. Reactivate Sleeping Account

**FR-008, FR-026**

```
POST /v1/accounts/{account_id}/reactivate
```

### Request

```json
{
  "proxy_url": "socks5://user:pass@9.10.11.12:1080"
}
```

### Response: 200 OK

```json
{
  "account_id": 42,
  "status": "active",
  "proxy_country": "RU",
  "geo_status": "OK"
}
```

### Response: 409 Conflict (proxy unhealthy)

```json
{
  "error": "proxy_unhealthy",
  "detail": "Provided proxy failed health check. Account remains sleeping."
}
```

---

## 5. Un-ban Account

**FR-023**

```
POST /v1/accounts/{account_id}/unban
```

No request body required.

### Response: 200 OK

```json
{
  "account_id": 42,
  "status": "active",
  "previous_ban_reason": "UserDeactivated"
}
```

---

## 6. Get Account Details

```
GET /v1/accounts/{account_id}
```

### Response: 200 OK

```json
{
  "account_id": 42,
  "phone": "+79001234567",
  "phone_country": "RU",
  "status": "active",
  "warmup_tier": "ready",
  "use_case": "cold_dm",
  "warmup_day": 30,
  "proxy": {
    "id": 7,
    "country": "RU",
    "type": "residential",
    "is_healthy": true
  },
  "daily_stats": {
    "resolve_count": 12,
    "messages_sent": 5,
    "invites_sent": 0
  },
  "last_activity_at": "2026-04-08T10:22:00Z"
}
```

---

## 7. Fleet Status

**FR-015, SC-007**

```
GET /v1/fleet/status
```

### Response: 200 OK

```json
{
  "total": 1250,
  "by_status": {
    "active": 800,
    "warmup": 300,
    "flood": 25,
    "sleeping": 100,
    "banned": 25
  },
  "watcher_sessions": {
    "active": 287,
    "capacity": 300
  },
  "timestamp": "2026-04-08T10:30:00Z"
}
```

---

## 8. Add Proxy to Reserve Pool

**FR-026**

```
POST /v1/proxies
```

### Request

```json
{
  "url": "socks5://user:pass@2.3.4.5:1080",
  "proxy_type": "residential"
}
```

### Response: 201 Created

```json
{
  "proxy_id": 55,
  "host": "2.3.4.5",
  "country": "DE",
  "proxy_type": "residential",
  "state": "reserve",
  "is_healthy": true
}
```

---

## 9. Health Probe

**FR-022**

```
GET /health
```

### Response: 200 OK

```json
{
  "status": "ok",
  "postgres": "connected",
  "redis": "connected"
}
```

### Response: 503 Service Unavailable

```json
{
  "status": "degraded",
  "postgres": "disconnected",
  "redis": "connected"
}
```

---

## 10. Metrics

**FR-022**

```
GET /metrics
```

Returns Prometheus text format. Key metrics exposed:

| Metric | Type | Description |
|--------|------|-------------|
| `fleet_accounts_total{status}` | Gauge | Account count by status |
| `fleet_tasks_dispatched_total{action}` | Counter | Tasks submitted by type |
| `fleet_tasks_completed_total{result}` | Counter | Tasks completed by result |
| `fleet_webhook_deliveries_total{status}` | Counter | Webhook delivery outcomes |
| `fleet_watcher_sessions_active` | Gauge | Current active watcher sessions |
| `fleet_proxy_health_failures_total` | Counter | Proxy health check failures |
| `fleet_geo_rejections_total` | Counter | Geo-mismatch rejections |
