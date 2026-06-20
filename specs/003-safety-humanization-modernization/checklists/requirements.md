# Requirements Quality Checklist: 003-safety-humanization-modernization

**Purpose**: Validate the spec is implementation-ready, captures every owner mandate and every audit defect, and is buildable **without soverein source**.
**Created**: 2026-06-20
**Feature**: [spec.md](../spec.md)

## Owner mandates captured

- [x] CHK001 Modernize `kurigram_for_n8n` only; soverein is read-only/out of scope (Context, §scope note)
- [x] CHK002 Test-first, always — failing test before code for every FR (FR-360, tasks.md ordering, Constitution VII)
- [x] CHK003 Integration tests really exercise limits/safety, not mocks of them (FR-305)
- [x] CHK004 Safe verification without a real TG session — fake-kurigram boundary only (FR-304/305)
- [x] CHK005 Time compression: virtual 24 h = real 30 min (48×) (FR-300/301/302, data-model §1)
- [x] CHK006 Full cycle = 3.5 real h covers a virtual week incl. weekly + nightly schedules (FR-304, SC-001)
- [x] CHK007 Several virtual sessions created and all tested (FR-303, US2 sc4, research R10)
- [x] CHK008 No reference to soverein at implementation time; all ported values in data-model.md (FR-361, R5)

## Audit defects → requirements (`function-limits-cross-repo.md` §5.3)

- [x] CHK010 #2 anti-ring/ASN declared-but-unenforced → enforced gate + coverage test (FR-310/311/312, SC-002)
- [x] CHK011 #3 rate-limit not atomic → Lua INCR+EXPIRE (FR-350, SC-004)
- [x] CHK012 #4 reactions/joins under by 5–10× → `mature` profile (FR-340, data-model §2)
- [x] CHK013 #6 no per-api_id/per-subnet budget → aggregate budgets, stricter-wins (FR-342)
- [x] CHK014 #7 FloodWait fallback 60 s → 300 s + escalation (FR-351, C-1)
- [x] CHK015 Premium axis unused → `is_premium ×2` clamped to KB ceiling (FR-341)

## Audit defects → requirements (`human-behavior-mechanisms-cross-repo.md` §7)

- [x] CHK020 typo injection + keystroke stochasticity (🔴 highest ROI) (FR-331, data-model §4)
- [x] CHK021 primitive linear typing replaced fleet-wide (🟠) (FR-330/333, C-3)
- [x] CHK022 presence/online-offline + rest-day cycle (🟠) (FR-320/323)
- [x] CHK023 DM-override window (soverein) ported (FR-322)
- [x] CHK024 unbounded caches → TTL/LRU bounds (🟠) (FR-352, data-model §7)
- [x] CHK025 scattered retry constants → unified RetryPolicy (🟡) (FR-353)
- [x] CHK026 config defaults so missing config never crashes (🟠) (FR-332, SC-006)

## Time-scale correctness

- [x] CHK030 Single TIME_SCALE drives clock + Redis TTL + humanizer sleep uniformly (FR-300/301/302)
- [x] CHK031 No-op at TIME_SCALE=1; prod behaviour identical (SC-003, R2)
- [x] CHK032 TTL floor max(1, …) at high scale (Edge Cases, R3)
- [x] CHK033 CI guard against raw datetime.now/asyncio.sleep/unscaled setex in safety modules (T014, R2)
- [x] CHK034 Stricter-of per-account vs aggregate budget (Edge Cases, contract)

## Test integrity (Constitution VII)

- [x] CHK040 Integration tests use real Postgres+Redis (FR-305)
- [x] CHK041 Only kurigram + webhook boundaries faked (FR-304/305)
- [x] CHK042 Gate-coverage test fails if a guard is removed (FR-312, SC-002)
- [x] CHK043 Coverage ≥80% on services/workers/watchers/api (SC-007)
- [x] CHK044 Each FR has a test committed before its code, verifiable in history (FR-360, tasks.md)

## Buildability without soverein

- [x] CHK050 Every jitter range/weight present (data-model §4)
- [x] CHK051 Every schedule bound/probability present (data-model §3)
- [x] CHK052 Cap profiles + premium ceilings present (data-model §2)
- [x] CHK053 Retry/FloodWait/cache constants present (data-model §6/§7)
- [x] CHK054 Misc ported timings present (data-model §8)

## Scope discipline

- [x] CHK060 TLS JA3/JA4 explicitly deferred to backlog (spec Edge/US5 note, R6)
- [x] CHK061 Warmup day-schedule unchanged; only cap profiles added (C-2)
- [x] CHK062 Proxy 1:1 preserved; subnet budget is additive, not a relaxation (plan Constitution Check VI)
