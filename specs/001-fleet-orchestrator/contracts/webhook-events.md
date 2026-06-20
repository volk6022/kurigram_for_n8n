# Webhook Events Contract: Fleet → n8n (Outbound)

**Phase**: 1 — Design & Contracts
**Branch**: `001-fleet-orchestrator`
**Date**: 2026-04-08

All webhooks are HTTP POST requests to the `webhook_url` provided by n8n at task submission (or the system-wide webhook URL for system events). All payloads are JSON. All deliveries follow the retry policy in FR-024 (5 attempts, exponential backoff, ~15 min total).

---

## Common Fields

Every webhook payload includes:

```json
{
  "event": "<event_type>",
  "timestamp": "2026-04-08T10:30:00Z",
  "fleet_version": "2.0.0"
}
```

---

## Task Events

### task_complete

Emitted when a task completes successfully.

```json
{
  "event": "task_complete",
  "task_id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "account_id": 42,
  "action": "send_message",
  "result": {
    "telegram_message_id": 98765,
    "peer_id": 123456789
  },
  "timestamp": "2026-04-08T10:30:05Z",
  "fleet_version": "2.0.0"
}
```

### task_failed

Emitted when a task exhausts retries or encounters a non-retryable error.

```json
{
  "event": "task_failed",
  "task_id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "account_id": 42,
  "action": "send_message",
  "error_code": "PEER_ID_INVALID",
  "error_message": "The peer ID is invalid for this account",
  "retry_count": 3,
  "timestamp": "2026-04-08T10:32:00Z",
  "fleet_version": "2.0.0"
}
```

---

## Account Events

### ban_alert

Emitted immediately when a ban-equivalent error is detected (Unauthorized, UserDeactivated). FR-012, FR-023.

```json
{
  "event": "ban_alert",
  "account_id": 42,
  "phone": "+79001234567",
  "ban_reason": "UserDeactivated",
  "task_id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "timestamp": "2026-04-08T10:30:10Z",
  "fleet_version": "2.0.0"
}
```

**Consequence**: Account status set to `banned`. No further tasks dispatched until admin un-ban.

### geo_reject

Emitted when a CRITICAL geo-mismatch is detected at action time (not just at onboarding). FR-003.

```json
{
  "event": "geo_reject",
  "account_id": 42,
  "phone_country": "RU",
  "proxy_country": "US",
  "task_id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "timestamp": "2026-04-08T10:28:00Z",
  "fleet_version": "2.0.0"
}
```

**Consequence**: Task rejected without execution. Account set to `sleeping`.

### flood_wait

Emitted when a FloodWait error is received. FR-013.

```json
{
  "event": "flood_wait",
  "account_id": 42,
  "task_id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "flood_seconds": 3600,
  "flood_until": "2026-04-08T11:30:00Z",
  "timestamp": "2026-04-08T10:30:00Z",
  "fleet_version": "2.0.0"
}
```

**Consequence**: Account set to `flood` until `flood_until`. Task deferred to next window after flood expires.

---

## Proxy Events

### proxy_fail_sleeping

Emitted when an assigned proxy fails health check and no geo-compatible reserve proxy is available. FR-008, FR-026.

```json
{
  "event": "proxy_fail_sleeping",
  "account_id": 42,
  "proxy": {
    "id": 7,
    "host": "1.2.3.4",
    "port": 1080,
    "country": "RU",
    "type": "residential"
  },
  "reserve_available": false,
  "timestamp": "2026-04-08T10:31:00Z",
  "fleet_version": "2.0.0"
}
```

**Consequence**: Account set to `sleeping`. No auto-recovery — admin must call reactivate endpoint.

### proxy_swap

Emitted when an assigned proxy fails and is automatically replaced by a healthy reserve proxy. FR-008, FR-026.

```json
{
  "event": "proxy_swap",
  "account_id": 42,
  "failed_proxy": {
    "id": 7,
    "host": "1.2.3.4",
    "country": "RU"
  },
  "new_proxy": {
    "id": 23,
    "host": "5.6.7.8",
    "country": "RU",
    "type": "residential"
  },
  "timestamp": "2026-04-08T10:31:05Z",
  "fleet_version": "2.0.0"
}
```

**Consequence**: Account retains `active` status. No admin action required.

---

## Warmup Events

### warmup_transition

Emitted at each warmup tier boundary. FR-011, Story 4.

```json
{
  "event": "warmup_transition",
  "account_id": 42,
  "previous_tier": "basic",
  "new_tier": "intermediate",
  "use_case": "cold_dm",
  "warmup_day": 13,
  "timestamp": "2026-04-08T09:00:00Z",
  "fleet_version": "2.0.0"
}
```

### warmup_complete

Emitted when account reaches `ready` tier.

```json
{
  "event": "warmup_complete",
  "account_id": 42,
  "use_case": "cold_dm",
  "total_days": 30,
  "new_status": "active",
  "timestamp": "2026-04-08T09:00:00Z",
  "fleet_version": "2.0.0"
}
```

---

## Watcher Events

### incoming_message

Emitted for every qualifying incoming Telegram message received by a watcher session. FR-004, Story 2. SLA: <5 seconds from receipt.

```json
{
  "event": "incoming_message",
  "account_id": 42,
  "message": {
    "message_id": 12345,
    "from": {
      "peer_id": 987654321,
      "username": "sender_user",
      "display_name": "John Doe"
    },
    "chat": {
      "peer_id": 987654321,
      "type": "user"
    },
    "text": "Hey, are you available?",
    "timestamp": "2026-04-08T10:29:58Z"
  },
  "timestamp": "2026-04-08T10:30:01Z",
  "fleet_version": "2.0.0"
}
```

---

## Delivery Guarantees

| Property | Value |
|----------|-------|
| Protocol | HTTP POST |
| Content-Type | `application/json` |
| Timeout per attempt | 10 seconds |
| Retry on | Non-2xx response OR network error |
| Max attempts | 5 |
| Backoff schedule | 30 s → 60 s → 120 s → 240 s → 480 s |
| On exhaustion | Mark `failed` in `webhook_deliveries`, emit full payload as structured log |
| Idempotency | n8n should handle duplicate delivery (at-least-once semantics) |

n8n must return a 2xx response to acknowledge receipt. Any other response triggers retry.
