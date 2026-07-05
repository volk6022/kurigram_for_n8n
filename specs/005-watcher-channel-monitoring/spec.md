# Feature 005 — Watcher Channel-Post Monitoring & Enriched Webhook Payload

## Problem

The real-time Watcher (`app/watchers/`) is the chosen engine for monitoring Telegram
news/job channels: a subscribed account receives every post as an incoming update and
the Watcher forwards it to n8n, which runs the LLM filter and forwards survivors to the
next instance (early job replies, filtered news).

Two defects block this today:

1. **Channel/broadcast posts crash the handler.** `UpdateHandler.handle_new_message`
   reads `message.from_user.id` unconditionally. A channel broadcast post has
   `from_user is None` → `AttributeError`. The Watcher therefore drops exactly the
   messages we want (channel posts) and only survives on user DMs/group messages.

2. **Production handler cannot open a DB session.** `watcher_process` passes the
   `session_maker` (a callable) as `db`, but the handler calls `db.execute(...)` which
   requires a live `AsyncSession`. In production every message would crash before the
   webhook fires.

Additionally, the webhook payload only carries a numeric `chat_id`, so the downstream
n8n workflow cannot route or prioritise by channel without a separate resolve.

## User Stories

### US1 — Channel post reaches n8n (P1)
As the n8n orchestrator, when a subscribed account's monitored **channel** publishes a
post, I receive an `incoming_message` webhook within 5s carrying the post text and the
channel's identity — so the LLM filter can classify it.

### US2 — Enriched, routable payload (P1)
As the n8n orchestrator, every incoming-message webhook includes `chat_username`,
`chat_title`, `chat_type`, and `is_channel_post` (plus the existing fields) — so I can
route/prioritise by source channel without an extra API round-trip.

### US3 — No duplicate forwards (P2)
As the n8n orchestrator, when the Watcher restarts and re-receives a recently seen
message, I do NOT get a duplicate webhook for the same `(chat_id, message_id)` — so an
early job reply is never sent twice.

## Acceptance Scenarios

- **S1.SC1** Given a subscribed account, when a channel broadcast post (`from_user=None`,
  `sender_chat=<channel>`) arrives, then a webhook fires within 5s with `event=incoming_message`,
  `is_channel_post=true`, `message` = post text, and `chat_username`/`chat_title` set.
- **S1.SC2** Given a normal user DM (existing behaviour), the webhook still fires and
  still carries `from_peer_id` = the sending user's id (no regression).
- **S2.SC1** Every webhook body contains keys: `chat_username`, `chat_title`,
  `chat_type`, `is_channel_post`, `sender_username`, in addition to the legacy keys
  (`event`, `account_id`, `from_peer_id`, `chat_id`, `message`, `message_id`, `date`).
- **S3.SC1** Given a `(chat_id, message_id)` already forwarded within the dedup TTL,
  when the same message is handled again, then no second webhook is sent.

## Non-Goals

- The LLM filter and routing themselves (live in n8n, out of scope).
- A persisted channel watchlist / polling cron (separate future feature).
- Backfill of historical posts (Watcher is forward-only; use `get_chat_history`).

## Constitution Check

- **I (Stateless)**: handler opens a per-message session from the maker and closes it;
  passively-observed peers flushed within that session. ✔
- **VII (TDD)**: unit tests for the pure payload builder + integration tests on real
  PG/Redis for the handler; webhook mocked with `respx`. ✔
- **n8n Contract**: "Watchers MUST send incoming-message webhooks for every qualifying
  update" — this feature makes channel posts qualifying and enriches the payload. ✔
- No change to Principles II–VI (geo/fingerprint/access-hash/rate/proxy untouched).
