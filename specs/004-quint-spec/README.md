# 004 — Quint formal spec + MBT adapter for the fleet safety/budget machine

A Quint (Informal Systems) state-machine specification of the kurigram_for_n8n
anti-ban core (spec 003), an **invariant** suite, and a **Model-Based-Testing
adapter** that replays Quint-generated traces against the real Python budget code.

See [plan.md](plan.md) for the why and the chain-of-trust argument.

## Files

| Path | What |
|------|------|
| `fleet_safety.qnt` | The spec: state vars, worker-dispatch transition, flood/ban/midnight, invariants, `run` tests |
| `adapter/itf.py` | Stdlib ITF (Informal Trace Format) reader |
| `adapter/test_conformance.py` | pytest MBT harness — replays traces + cap-boundary tests vs **real** `app.services.budget` |
| `adapter/conftest.py` | puts `fleet_manager/` on `sys.path` |
| `traces/*.itf.json` | exported MBT traces (`quint run --mbt --out-itf`) |
| `analysis/*.md` | sub-agent digests of the real code the spec/adapter mirror |

## The invariants (`fleet_safety.qnt`)

- `inv_budget_per_account` — `consumed[(acc,act)] ≤` effective per-account cap.
- `inv_budget_api` / `inv_budget_net` — api_id / /24 aggregate counters never exceed
  their cap (the cascade-axis bound, FR-342).
- `inv_banned_terminal` — once `banned`, stays `banned`.
- `inv_flood_idle` — a flooded account is never mid-dispatch.
- `inv_all` — the conjunction (what you check).

Stricter-wins (FR-342) is encoded structurally: `dispatch` requires **both**
per-account and aggregate headroom, exactly like `budget.decide()`.

## What mirrors the real code (so MBT is honest)

The budget core is a faithful port of `app/services/budget.py` (verified by the
`analysis/budget.md` sub-agent digest): the exact action keys
(`messages_per_day` …), `RATE_LIMITS` conservative/mature tables, `PREMIUM_CEILINGS`,
`_aggregate_cap = max(per_account, round(0.6·per·members))`, the `SENSITIVE_ACTIONS`
set, and the `decide()` stricter-of logic. The adapter reads real counters through the
same `rate_limit_peek` the budget code uses — no key-format guessing.

## How to run

```sh
# 1. static + invariant (simulator)
quint typecheck fleet_safety.qnt
quint run fleet_safety.qnt --invariant=inv_all --max-steps=40 --max-samples=20000

# 2. deterministic guard/non-vacuity proofs
quint test fleet_safety.qnt --match "_test$"

# 3. (re)generate MBT traces
quint run fleet_safety.qnt --invariant=inv_all --mbt \
      --max-steps=40 --max-samples=2000 --n-traces=20 --out-itf=traces/run.itf.json

# 4. conformance vs the real budget code (Redis on :6379 required)
cd ../../fleet_manager && REDIS_URL=redis://localhost:6379 \
      uv run pytest ../specs/004-quint-spec/adapter -o addopts="" -q
```

## Status (validated 2026-06-22)

- `quint typecheck` — clean.
- `quint run --invariant=inv_all` — **[ok]**, 20 000 samples, 41-step traces.
- `quint test --match "_test$"` — **4 passing** (fifo / cap-blocks-overage / midnight-reset / ban-terminal).
- Adapter conformance — **22 passing** (20 trace replays + per-account & aggregate cap boundaries) against the real `budget.check_and_consume` on live Redis.
- **Non-vacuity proven**: removing the budget guards makes `cap_blocks_overage_test`
  fail (`QNT511`) while unrelated tests still pass.

## Honest gaps / scope

- **`quint verify` (exhaustive, bounded) is not yet run**: Apalache needs **JDK ≥ 17**;
  this host has JDK 1.8. Random `quint run` is `[ok]` but `[ok] ≠ proof`. Install
  Temurin 17 then: `quint verify fleet_safety.qnt --invariant=inv_all`. The random
  simulator also cannot reach the high real caps (20–100) within a bounded trace — the
  cap boundaries are instead proven on the real code by the adapter and by the
  deterministic `run` tests.
- **Model scope is the budget/lifecycle core.** FIFO, flood, ban appear as abstract
  transitions; their full worker-path wiring (advisory locks, escalation arithmetic,
  schedule/presence) is covered by the existing `fleet_manager/tests` suite and the
  003 accelerated cycle, not re-derived here. Humanizer delay *distributions* are
  out of scope (statistical, not a safety invariant).
- The conformance harness tests the budget **function**; it calls `check_and_consume`
  for `resolves_per_day` too (valid, non-sensitive), even though the worker routes
  reads through a separate read-budget gate.
