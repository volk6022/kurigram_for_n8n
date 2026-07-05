# Plan — Feature 005 Watcher Channel-Post Monitoring

## Approach

Split the payload construction into a **pure function** so it is unit-testable without
DB/Redis (mirrors `_read_helpers.build_chat_info`). The handler keeps only the
side-effecting concerns (peer upsert, dedup, webhook send) and owns its session.

## Changes

1. **`app/watchers/_message_payload.py`** (new) — `build_incoming_message_payload(account_id, message) -> dict`.
   - Source id (`from_peer_id`) resolution order: `from_user.id` → `sender_chat.id` → `chat.id`.
   - `is_channel_post` = chat type is `channel`.
   - Enriched keys: `chat_username`, `chat_title`, `chat_type`, `is_channel_post`,
     `sender_username`, `sender_chat_id`. Legacy keys preserved.
   - Text = `message.text or message.caption or ""`.

2. **`app/db/redis_client.py`** — `seen_message_setnx(redis, chat_id, message_id, ttl=3600) -> bool`
   (SETNX; returns True when this is the first sighting → proceed, False → duplicate).

3. **`app/watchers/update_handler.py`** — accept `db` as a **session_maker**; open
   `async with db() as session`. Guard `from_user is None`. Dedup via
   `seen_message_setnx` before sending. Upsert peer only when there is a real user.

4. **`app/watchers/watcher_process.py`** — already passes `session_maker`; no change
   needed beyond confirming the contract (add a clarifying comment).

## Tests (written first — red)

- `tests/unit/test_message_payload.py` — builder: DM, channel post, group anon, missing text.
- `tests/integration/test_watcher_channel_posts.py` — S1.SC1 (channel post webhook),
  S2.SC1 (enriched keys), S3.SC1 (dedup suppresses second send).
- Update `tests/integration/test_watcher_webhook.py::test_s2_sc1` to pass `session_maker`
  (contract fix) and assert enriched keys present (S1.SC2 no-regression).

## RAM/CPU budget

No change: same one-session-per-message pattern, one extra Redis SETNX per message
(O(1), TTL-bounded). Within existing Watcher session/memory envelope.

## Data model

No schema change required. (Dedup lives in Redis; peer upsert uses existing
`global_peers`.) Migration: none.
