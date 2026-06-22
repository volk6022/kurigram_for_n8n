"""Model-Based-Testing conformance: replay Quint traces of fleet_safety.qnt against
the REAL app.services.budget.check_and_consume on a live Redis.

Chain of trust (quint-usage skill §8):
    quint run(model)        ⟹ the budget invariants hold in the model
  + this conformance test    ⟹ the real budget code behaves like the model
    ───────────────────────────────────────────────────────────────────────
  ⟹ the budget invariants hold in the real Python code.

Scope: the BUDGET counters (per-account + api_id + /24 aggregates, stricter-wins,
midnight reset). Lifecycle vars in the model (status/inFlight/clock — FIFO, flood,
ban) are worker-level concerns covered elsewhere (tests/, lifecycle.md); the
abstraction function projects only the observable budget state.

Run (Redis on :6379 required):
    cd fleet_manager && uv run pytest ../specs/004-quint-spec/adapter -v
"""
from __future__ import annotations

import asyncio
import glob
import os
import pathlib

import pytest
import redis.asyncio as aioredis

from itf import load_states  # adapter/ is on sys.path during collection

from app.core.clock import Clock          # real time-scale clock
from app.services import budget           # the code under test
from app.db import redis_client as rc     # real peek/increment (no key-format guessing)

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379")
# only the fleet_safety (budget) traces — anti_ring traces have a different var shape
TRACES = sorted(glob.glob(str(pathlib.Path(__file__).resolve().parent.parent / "traces" / "run*.itf.json")))

# ---- model("a1") <-> real(account_id/api_id/subnet) topology, matching fleet_safety.qnt
ACC_ID = {"a1": 1, "a2": 2, "a3": 3}
API_OF = {"a1": "apiX", "a2": "apiX", "a3": "apiY"}
NET_OF = {"a1": "netX", "a2": "netX", "a3": "netY"}
API_ID = {"apiX": 100, "apiY": 200}
NET_SUB = {"netX": "10.0.0", "netY": "10.0.1"}
USE_CASE = {"a1": "cold_dm", "a2": "cold_dm", "a3": "inviting"}
API_MEMBERS = {"apiX": 2, "apiY": 1}
NET_MEMBERS = {"netX": 2, "netY": 1}
SENSITIVE = {"messages_per_day", "joins_per_day", "invites_per_day"}


def _acct_key(acc, act):    return f"budget:acct:{ACC_ID[acc]}:{act}"
def _api_key(api, act):     return f"budget:api:{API_ID[api]}:{act}"
def _net_key(net, act):     return f"budget:net:{NET_SUB[net]}:{act}"


async def _consume(redis, clock, acc, act):
    """Drive the real budget gate for a model dispatch(acc, act)."""
    api = API_OF[acc]
    net = NET_OF[acc]
    return await budget.check_and_consume(
        redis, clock,
        account_id=ACC_ID[acc],
        api_id=API_ID[api],
        proxy_subnet=NET_SUB[net],
        action=act,
        use_case=USE_CASE[acc],
        cap_profile="conservative",
        is_premium=False,
        api_id_member_count=API_MEMBERS[api],
        subnet_member_count=NET_MEMBERS[net],
    )


async def _abstract(redis, acct_keys, api_keys, net_keys):
    """Project the real Redis budget state into the model's three counter maps,
    reading via the SAME rate_limit_peek the budget code uses (no key-format guess)."""
    out_acct = {(acc, act): await rc.rate_limit_peek(redis, _acct_key(acc, act)) for (acc, act) in acct_keys}
    out_api = {(api, act): await rc.rate_limit_peek(redis, _api_key(api, act)) for (api, act) in api_keys}
    out_net = {(net, act): await rc.rate_limit_peek(redis, _net_key(net, act)) for (net, act) in net_keys}
    return out_acct, out_api, out_net


@pytest.mark.parametrize("trace_path", TRACES, ids=[pathlib.Path(p).stem for p in TRACES])
def test_trace_conformance(trace_path):
    """Every model step replayed against the real budget code; the real counters must
    equal the model's after each step. A dispatch the model took must be ALLOWED by the
    real gate; a midnight must reset every counter."""
    if not TRACES:
        pytest.skip("no traces exported yet (run quint run --mbt --out-itf)")

    async def run():
        redis = aioredis.from_url(REDIS_URL, decode_responses=True)
        try:
            await redis.ping()
        except Exception as exc:  # honest skip, never a silent pass
            pytest.skip(f"Redis unavailable at {REDIS_URL}: {exc}")
        clock = Clock(time_scale=1.0)
        await redis.flushdb()

        states = load_states(trace_path)
        acct_keys = list(states[0]["consumedAcct"].keys())
        api_keys = list(states[0]["consumedApi"].keys())
        net_keys = list(states[0]["consumedNet"].keys())

        for i in range(1, len(states)):
            st = states[i]
            action = st["mbt::actionTaken"]
            picks = st["mbt::nondetPicks"]

            if action == "dispatchStep":
                acc, act = picks["acc"], picks["act"]
                dec = await _consume(redis, clock, acc, act)
                assert dec.allowed, (
                    f"{pathlib.Path(trace_path).stem} step {i}: model took dispatch({acc},{act}) "
                    f"but real budget DENIED it (binding={dec.binding}, reason={dec.reason})"
                )
            elif action == "midnight":
                await redis.flushdb()  # virtual-midnight TTL expiry == counters reset to 0
            # complete / flood / ban / recoverFlood / tick: no effect on budget counters

            a, p, n = await _abstract(redis, acct_keys, api_keys, net_keys)
            assert a == st["consumedAcct"], f"per-account divergence at step {i} after {action}"
            assert p == st["consumedApi"], f"api aggregate divergence at step {i} after {action}"
            assert n == st["consumedNet"], f"subnet aggregate divergence at step {i} after {action}"

        await redis.aclose()

    asyncio.run(run())


def test_per_account_cap_boundary():
    """cold_dm messages cap = 20 (conservative). The real gate allows exactly 20 then
    denies the 21st with binding=per_account — the per-account leg of stricter-wins."""
    async def run():
        redis = aioredis.from_url(REDIS_URL, decode_responses=True)
        try:
            await redis.ping()
        except Exception as exc:
            pytest.skip(f"Redis unavailable at {REDIS_URL}: {exc}")
        clock = Clock(time_scale=1.0)
        await redis.flushdb()

        for i in range(20):
            dec = await _consume(redis, clock, "a1", "messages_per_day")
            assert dec.allowed, f"message #{i+1}/20 should be allowed"
        dec = await _consume(redis, clock, "a1", "messages_per_day")
        assert not dec.allowed
        assert dec.binding == "per_account"
        assert dec.reason == "account_cap"
        await redis.aclose()

    asyncio.run(run())


def test_aggregate_cap_boundary():
    """a1 and a2 share api_id apiX (members=2). Each per-account messages cap is 20
    (combined 40), but the api aggregate cap = max(20, round(0.6*20*2)) = 24. So the
    real gate allows exactly 24 combined, then denies with binding=aggregate even though
    each account still has per-account headroom — the aggregate leg of stricter-wins."""
    async def run():
        redis = aioredis.from_url(REDIS_URL, decode_responses=True)
        try:
            await redis.ping()
        except Exception as exc:
            pytest.skip(f"Redis unavailable at {REDIS_URL}: {exc}")
        clock = Clock(time_scale=1.0)
        await redis.flushdb()

        allowed = 0
        # 12 from a1 then 12 from a2 = 24 combined, each individually under its 20 cap.
        for acc in ("a1", "a2"):
            for _ in range(12):
                dec = await _consume(redis, clock, acc, "messages_per_day")
                assert dec.allowed
                allowed += 1
        assert allowed == 24
        # a1 has only done 12 (per-account headroom 8) but the api aggregate is saturated.
        dec = await _consume(redis, clock, "a1", "messages_per_day")
        assert not dec.allowed
        assert dec.binding == "aggregate"
        assert dec.reason == "aggregate_cap"
        await redis.aclose()

    asyncio.run(run())
