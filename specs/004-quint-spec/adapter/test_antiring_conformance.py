"""Conformance: real WarmupPipeline._would_form_ring vs the anti_ring.qnt reachability.

The function under test does a BFS over the WarmupCrossPair graph (edges
source->target) starting at `target`, returning True iff `target` can reach `source`
— i.e. adding source->target would close a ring. `anti_ring.qnt` formalizes the same
thing as `wouldFormRing(s, t, edges) = reachable(t, edges).contains(s)`.

This test builds several real graphs in Postgres and, for EVERY ordered node pair,
asserts the real DB-backed function agrees with a pure-Python reference. No hand-picked
expected values (those are error-prone); coverage is enforced by requiring each graph to
exercise both a True and a False outcome. Rows are flushed (visible to the same-session
query) then rolled back, so the test never pollutes the DB.

    anti_ring.qnt  ⟹ the acyclicity invariant rests on wouldFormRing
  + this test       ⟹ the real _would_form_ring computes that reachability
    ────────────────────────────────────────────────────────────────────
  ⟹ the real warmup gate rejects exactly the ring-closing edges.

Run (Postgres on :5434 with the schema applied):
    cd fleet_manager && DATABASE_URL=postgresql+asyncpg://fleet_user:fleet_password@localhost:5434/fleet_test \
      uv run pytest ../specs/004-quint-spec/adapter/test_antiring_conformance.py -o addopts="" -q
"""
from __future__ import annotations

import asyncio
import os
from collections import deque
from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.models import Account, ApiCredential, Proxy, WarmupCrossPair  # adapter/conftest.py adds fleet_manager
from app.services.warmup import WarmupPipeline

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+asyncpg://fleet_user:fleet_password@localhost:5434/fleet_test",
)


def reachable(start: int, edges: dict[int, list[int]]) -> set[int]:
    visited: set[int] = set()
    queue: deque[int] = deque([start])
    while queue:
        cur = queue.popleft()
        if cur in visited:
            continue
        visited.add(cur)
        for nb in edges.get(cur, []):
            if nb not in visited:
                queue.append(nb)
    return visited


def would_form_ring(source: int, target: int, edges: dict[int, list[int]]) -> bool:
    """Reference, identical to anti_ring.qnt: target reaches source."""
    return source in reachable(target, edges)


async def _check_graph(n_accounts: int, edges_idx: list[tuple[int, int]], suffix: int):
    engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
    sm = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with sm() as db:
            cred = ApiCredential(api_id=90_000_000 + suffix, api_hash="a" * 64, account_count=0)
            db.add(cred)
            await db.flush()
            proxy = Proxy(
                url=f"socks5://u:p@10.9.{suffix}.1:1080", proxy_type="residential",
                country="RU", tz_offset=10800, state="assigned", is_healthy=True,
            )
            db.add(proxy)
            await db.flush()

            accounts = []
            for i in range(n_accounts):
                acc = Account(
                    status="warmup", warmup_tier="fresh", use_case="reactions",
                    phone=f"+79{suffix:02d}00000{i:02d}", phone_country="RU",
                    session_string=f"ar{suffix}_{i}", api_credential_id=cred.id, proxy_id=proxy.id,
                    device_model="Samsung Galaxy S21", system_version="12", app_version="9.1.0",
                    lang_code="ru", system_lang_code="ru-RU",
                )
                db.add(acc)
                accounts.append(acc)
            await db.flush()
            ids = [a.id for a in accounts]

            for (s, t) in edges_idx:
                db.add(WarmupCrossPair(
                    source_account_id=ids[s], target_account_id=ids[t],
                    action_type="cross_message_reply", cooldown_until=datetime.now(timezone.utc),
                ))
            await db.flush()

            edges_ref: dict[int, list[int]] = {}
            for (s, t) in edges_idx:
                edges_ref.setdefault(ids[s], []).append(ids[t])

            pipeline = WarmupPipeline()
            outcomes = []
            # EVERY ordered pair (s != t): real DB BFS must match the reference.
            for s in range(n_accounts):
                for t in range(n_accounts):
                    if s == t:
                        continue
                    ref = would_form_ring(ids[s], ids[t], edges_ref)
                    real = await pipeline._would_form_ring(ids[s], ids[t], db)
                    assert real == ref, (
                        f"divergence on edge {s}->{t}: real={real} reference={ref}"
                    )
                    outcomes.append(ref)
            # non-vacuity: the graph must exercise both a ring and a non-ring decision.
            assert any(outcomes) and not all(outcomes), "graph must cover both True and False"

            await db.rollback()  # leave the DB exactly as found
    finally:
        await engine.dispose()


def _run(coro_factory):
    async def wrapped():
        engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
        try:
            async with engine.connect():
                pass
        except Exception as exc:  # honest skip — never a silent pass
            await engine.dispose()
            pytest.skip(f"PostgreSQL unavailable at {DATABASE_URL}: {exc}")
        await engine.dispose()
        await coro_factory()
    asyncio.run(wrapped())


def test_tree_graph():
    # 0->1->2, 0->3->4 (acyclic): back-edges where target reaches source ring.
    _run(lambda: _check_graph(5, [(0, 1), (1, 2), (0, 3), (3, 4)], suffix=1))


def test_cycle_graph():
    # 0->1->2->3->1 (contains the cycle 1->2->3->1).
    _run(lambda: _check_graph(4, [(0, 1), (1, 2), (2, 3), (3, 1)], suffix=2))


def test_disconnected_graph():
    # Two branches A(0->1->2) and B(3->4): cross-branch never forms a ring.
    _run(lambda: _check_graph(5, [(0, 1), (1, 2), (3, 4)], suffix=3))
