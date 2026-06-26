# 004 — Quint formal spec for the fleet safety/budget state machine

**Branch**: `004-quint-spec` · **Created**: 2026-06-22

## Why

`003` made the anti-ban machinery *enforced* (budget gate, FIFO, warmup tiers,
anti-ring, flood escalation) and validated it with a 3.5 h accelerated integration
run. That run is an excellent *dynamic* check but it samples one execution. A Quint
model gives us a **state-machine specification** of the same safety properties plus
a **Model-Based-Testing (MBT) adapter** that replays Quint-generated traces against
the real Python budget code — so the invariants are checked against many executions,
and any future regression that lets the code consume past a cap (or skip a gate)
breaks a test loudly.

The chain of trust (per the quint-usage skill §8):

```
quint run/verify(model)  ⟹  safety invariants hold in the MODEL
  + pytest conformance    ⟹  the real budget code behaves like the model
  ─────────────────────────────────────────────────────────────────────
  ⟹  the safety invariants hold in the real Python code
```

## Scope of the model

We formalize the **per-account safety + daily-budget + warmup lifecycle** — the part
of `003` with the strongest invariants and the cleanest real-code MBT target
(`app/services/budget.py::check_and_consume`). Out of model scope (documented, not
formalized): humanizer delay *distributions* (statistical, not a safety invariant)
and the wall-clock Clock arithmetic (already guarded by `test_time_invariant.py`).

## Deliverables

1. `fleet_safety.qnt` — the Quint spec (state vars, the worker-dispatch transition,
   warmup/flood/ban/midnight transitions) + **invariants**.
2. `adapter/` — Python MBT harness: ITF reader, abstraction function, action mapping,
   `pytest` conformance test against the real `budget` service.
3. `traces/` — exported ITF traces (`quint run --mbt --out-itf`).
4. `analysis/` — sub-agent digests of the real code the spec/adapter must match.

## Invariants (the payload)

- `inv_budget_per_account` — `consumed[(acc,action)] <= cap(acc,action)` always.
- `inv_budget_aggregate` — `apiConsumed`/`subnetConsumed` never exceed their aggregate
  cap (the cascade-axis bound, FR-342).
- `inv_stricter_wins` — a dispatch consumes only when **both** per-account and the
  applicable aggregate have headroom (effective cap = min, FR-342).
- `inv_fifo` — at most one in-flight task per account (FR-021 / advisory lock).
- `inv_warmup_gating` — a `warmup` account only emits actions allowed by its tier.
- `inv_blocked_no_action` — `banned`/`sleeping`/`flood` accounts emit no actions.
- `inv_banned_terminal` — once `banned`, stays `banned` (ghost-set tracked).
- `inv_flood_respected` — no dispatch while `clock < floodUntil[acc]`.

## Toolchain note (honest)

- Installed: **Quint 0.32.0**, **Node 24** → `quint parse/typecheck/run/test` and ITF
  export all work; the simulator + MBT conformance path is fully usable.
- **`quint verify` now passes** (Apalache 0.56.1 on **Temurin 25 LTS**) — all three modules
  are exhaustively `[ok]` to depths 10 / 7 / 7. Getting there on Windows needed two
  workarounds (manual curl of the Apalache tarball; running the gRPC server ourselves to
  dodge a Node `spawn EINVAL` on the `.bat` launcher) — both documented in the README.

## Verification

```sh
quint typecheck fleet_safety.qnt
quint run fleet_safety.qnt --invariant=inv_all --max-steps=40 --max-samples=20000
quint run fleet_safety.qnt --invariant=inv_all --mbt --n-traces=50 \
      --out-itf=traces/run.itf.json
cd adapter && uv run pytest test_conformance.py   # replays traces vs real budget code
# later, with JDK17: quint verify fleet_safety.qnt --invariant=inv_all
```
