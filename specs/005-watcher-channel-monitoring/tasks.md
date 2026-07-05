# Tasks — Feature 005

- [ ] T1 (RED) Unit tests `tests/unit/test_message_payload.py` for the pure builder.
- [ ] T2 (RED) Integration tests `tests/integration/test_watcher_channel_posts.py`
      (S1.SC1 channel post, S2.SC1 enriched keys, S3.SC1 dedup).
- [ ] T3 (RED) Update `test_watcher_webhook.py::test_s2_sc1` to the session_maker
      contract + assert enriched keys (S1.SC2 no-regression).
- [ ] T4 (GREEN) `app/watchers/_message_payload.py` pure builder.
- [ ] T5 (GREEN) `seen_message_setnx` in `app/db/redis_client.py`.
- [ ] T6 (GREEN) Rewrite `app/watchers/update_handler.py` (session ownership, channel
      posts, dedup, enriched payload via builder).
- [ ] T7 (GREEN) Clarifying comment in `watcher_process.py`.
- [ ] T8 Run unit + integration suite (real PG/Redis), ensure green + no regression.
- [ ] T9 Launch: bring up gateway/worker + a watcher process; subscribe account id=6
      to the vetted channels; observe a live enriched webhook.
