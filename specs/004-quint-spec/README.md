# 004 — Quint formal spec + MBT adapter for the fleet safety/budget machine

A Quint (Informal Systems) state-machine specification of the kurigram_for_n8n
anti-ban core (spec 003), an **invariant** suite, and a **Model-Based-Testing
adapter** that replays Quint-generated traces against the real Python budget code.

See [plan.md](plan.md) for the why and the chain-of-trust argument.

## Files

| Path | What |
|------|------|
| `fleet_safety.qnt` | Module 1 — per-account safety/budget/lifecycle: worker-dispatch transition, flood/ban/midnight, budget invariants, `run` tests |
| `anti_ring.qnt` | Module 2 — the warmup cross-pair **graph**: 48 h cooldown + ring rejection (`_would_form_ring`), acyclicity invariant |
| `warmup_tiers.qnt` | Module 3 — warmup **tier progression**: cumulative-day promotion, no-premature-promotion invariant |
| `adapter/itf.py` | Stdlib ITF (Informal Trace Format) reader |
| `adapter/test_conformance.py` | pytest MBT harness — replays traces + cap-boundary tests vs **real** `app.services.budget` |
| `adapter/test_antiring_conformance.py` | pytest — real `WarmupPipeline._would_form_ring` vs the model's reachability semantics (PG-backed) |
| `adapter/conftest.py` | puts `fleet_manager/` on `sys.path` |
| `traces/*.itf.json` | exported MBT traces (`quint run --mbt --out-itf`) |
| `analysis/*.md` | sub-agent digests of the real code the spec/adapter mirror |

## The invariants (the payload)

**`fleet_safety.qnt`** (budget/lifecycle):
- `inv_budget_per_account` — `consumed[(acc,act)] ≤` effective per-account cap.
- `inv_budget_api` / `inv_budget_net` — api_id / /24 aggregate counters never exceed
  their cap (the cascade-axis bound, FR-342).
- `inv_banned_terminal` — once `banned`, stays `banned`.
- `inv_flood_idle` — a flooded account is never mid-dispatch.

Stricter-wins (FR-342) is encoded structurally: `dispatch` requires **both**
per-account and aggregate headroom, exactly like `budget.decide()`.

**`anti_ring.qnt`** (warmup cross-pair graph, FR-311):
- `inv_acyclic` — for every edge s→t, t can't reach s ⇒ the graph is always a forest
  (no rings). An edge is admitted only past the 48 h cooldown and only when
  `wouldFormRing` (= the real `_would_form_ring` BFS) is false.
- `inv_no_self_loop` — no self-pairs.

**`warmup_tiers.qnt`** (tier progression, FR-110):
- `inv_no_premature` — an account never sits at a tier whose predecessor's cumulative
  day budget it hasn't met (no premature promotion); `promote` mirrors
  `advance_tier_if_due` + `_cumulative_days`.

## What mirrors the real code (so MBT is honest)

The budget core is a faithful port of `app/services/budget.py` (verified by the
`analysis/budget.md` sub-agent digest): the exact action keys
(`messages_per_day` …), `RATE_LIMITS` conservative/mature tables, `PREMIUM_CEILINGS`,
`_aggregate_cap = max(per_account, round(0.6·per·members))`, the `SENSITIVE_ACTIONS`
set, and the `decide()` stricter-of logic. The adapter reads real counters through the
same `rate_limit_peek` the budget code uses — no key-format guessing.

## How to run

```sh
# 1. static + invariant (simulator) — per module
for m in fleet_safety anti_ring warmup_tiers; do
  quint typecheck $m.qnt
  quint run $m.qnt --invariant=inv_all --max-steps=40 --max-samples=20000
done

# 2. deterministic guard/non-vacuity proofs (the "_test$" match is REQUIRED)
quint test fleet_safety.qnt --match "_test$"
quint test anti_ring.qnt    --match "_test$"
quint test warmup_tiers.qnt --match "_test$"

# 3. (re)generate MBT traces
quint run fleet_safety.qnt --invariant=inv_all --mbt \
      --max-steps=40 --max-samples=2000 --n-traces=20 --out-itf=traces/run.itf.json

# 4. conformance vs the real budget code (Redis on :6379 required)
cd ../../fleet_manager && REDIS_URL=redis://localhost:6379 \
      uv run pytest ../specs/004-quint-spec/adapter -o addopts="" -q
```

## Status (validated 2026-06-22)

All three modules `quint typecheck` clean. `quint run --invariant=inv_all` → **[ok]**
(20 000 samples each). `quint test --match "_test$"`:

| Module | run tests | mutation proof (guard removed) |
|--------|-----------|--------------------------------|
| `fleet_safety` | 4 (fifo / cap-blocks-overage / midnight-reset / ban-terminal) | `cap_blocks_overage_test` fails `QNT511` |
| `anti_ring` | 4 (rejects-cycle / allows-tree / cooldown-blocks / cooldown-expires) | `quint run` finds a **cycle** counterexample |
| `warmup_tiers` | 3 (needs-days / after-days / full-ladder) | `quint run` finds a premature-promotion **[violation]** |

The anti-ring and warmup invariants are reachable by random simulation, so the mutant
violations are found by `quint run` directly — the budget caps (20–100) are too high for
random sim, so they are pinned by the deterministic `run` tests + the adapter instead.

`quint verify` (Apalache, **exhaustive** up to the step bound — JDK 25 LTS, see below):

| Module | bound | result | time |
|--------|-------|--------|------|
| `warmup_tiers` | depth 10 | **[ok]** no violation | 20 s |
| `fleet_safety` | depth 7  | **[ok]** no violation | 147 s |
| `anti_ring`    | depth 7  | **[ok]** no violation | 229 s |

(Deeper bounds time out: the budget tuple-maps and the symbolic reachability fixpoint
blow up the SMT search past these depths — a tool-capacity limit, not a found bug.)

Adapter conformance (vs the **real** Python, live infra):
- `test_conformance.py` — **22 passing**: 20 trace replays + per-account(20) & aggregate(24)
  cap boundaries against `budget.check_and_consume` on Redis.
- `test_antiring_conformance.py` — real `_would_form_ring` vs the model's reachability on
  PostgreSQL (tree / cycle / disconnected graphs).

## Running `quint verify` on Windows (how the bounds above were produced)

`quint verify` needs a JVM for Apalache — **any JDK ≥ 17** (17 is the documented floor,
not a target). We use **Temurin 25 LTS** (`C:\Program Files\Eclipse Adoptium\jdk-25.*`).
Two Windows-specific snags and their fixes:

1. **Apalache auto-download dies** (`Error unpacking .tgz: TypeError: terminated`) — Node's
   fetch drops the large (~131 MB) tarball mid-stream behind the proxy/VPN. Fix: fetch it
   with curl + resume and extract into Quint's cache:
   ```sh
   curl -L -C - --retry 10 --retry-all-errors -o apalache.tgz \
     https://github.com/apalache-mc/apalache/releases/download/v0.56.1/apalache.tgz
   tar xzf apalache.tgz -C ~/.quint/apalache-dist-0.56.1   # -> apalache/lib/apalache.jar
   ```
2. **`quint verify` then fails with `spawn EINVAL`** — Node ≥ 20 refuses to `spawn` the
   `apalache-mc.bat` launcher without a shell (post-CVE-2024-27980). Fix: run the Apalache
   gRPC server yourself and point Quint at it:
   ```sh
   export JAVA_HOME="/c/Program Files/Eclipse Adoptium/jdk-25.0.3.9-hotspot"
   export PATH="$JAVA_HOME/bin:$PATH"
   java -jar ~/.quint/apalache-dist-0.56.1/apalache/lib/apalache.jar server &   # port 8822
   quint verify fleet_safety.qnt --invariant=inv_all --max-steps=7 --server-endpoint=localhost:8822
   ```

## Honest scope

- Random `quint run` cannot reach the high real caps (20–100) within a bounded trace, so
  the budget cap *boundaries* are pinned by the adapter + the deterministic `run` tests;
  `quint verify` exhaustively covers the reachable depths in the table above.
- **Model scope is the budget/lifecycle core.** FIFO, flood, ban appear as abstract
  transitions; their full worker-path wiring (advisory locks, escalation arithmetic,
  schedule/presence) is covered by the existing `fleet_manager/tests` suite and the
  003 accelerated cycle, not re-derived here. Humanizer delay *distributions* are
  out of scope (statistical, not a safety invariant).
- The conformance harness tests the budget **function**; it calls `check_and_consume`
  for `resolves_per_day` too (valid, non-sensitive), even though the worker routes
  reads through a separate read-budget gate.
