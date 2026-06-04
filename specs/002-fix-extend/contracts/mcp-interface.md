# Contract: MCP Interface (fleet ↔ MCP client)

**Branch**: `002-fix-extend` | **Date**: 2026-06-04 | **FR-126/127/128**

The MCP server is a thin adapter over the shared `fleet_service` layer. Every tool mirrors a REST operation 1:1 and preserves the async-webhook result contract (results are delivered to the caller-provided `webhook_url`, not returned synchronously).

## Transport & auth

- Transports: stdio (for local agents) and streamable-HTTP on `MCP_HTTP_PORT` (default 8001).
- Auth: each tool call MUST carry the API key (`MCP_API_KEY`, falling back to `API_KEY`). Unauthenticated → tool returns an error result `{"error":"unauthorized"}` and performs no side-effect.

## Tools

### `dispatch_action`
Mirror of `POST /v1/action`.
Input:
```json
{
  "account_id": 42,
  "action": "send_message|join_group|react|resolve_username|invite_to_group",
  "payload": { "...action-specific..." },
  "webhook_url": "https://n8n.example.com/webhook/abc",
  "priority": 5
}
```
Output: `{"task_id": "<uuid>", "status": "queued", "account_id": 42}` — identical to REST 202 body. Geo-CRITICAL → `{"error":"geo_mismatch", "account_id":42}` and account → sleeping + system webhook (same as REST 409).

### `get_task_status`
Input: `{"task_id": "<uuid>"}` → `{"task_id","status","result?","error_code?"}`.

### `onboard_account`
Mirror of `POST /v1/accounts`. Input mirrors gateway-api.md §2; output mirrors the 201 body (account_id, geo_status, device_fingerprint, warmup_tier, status). Geo-mismatch → `{"error":"geo_mismatch"}`, no row created.

### `get_fleet_status`
Mirror of `GET /v1/fleet/status` → `{total, by_status{}, watcher_sessions{}, timestamp}`.

### `get_account`
Input `{"account_id": 42}` → mirror of `GET /v1/accounts/{id}`.

### `add_reserve_proxy`
Mirror of `POST /v1/proxies`. Input `{url, proxy_type}` → `{proxy_id, host, country, proxy_type, state, is_healthy}`.

## Parity requirement (SC-105)

For identical inputs, `dispatch_action` (MCP) and `POST /v1/action` (REST) MUST persist byte-identical Task records (same `task_type`, `payload`, `priority`, validation outcome). Enforced by both calling `fleet_service.dispatch_action(...)`.
