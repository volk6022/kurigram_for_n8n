// -*- mode: quint -*-
// Warmup tier progression for spec 003 (FR-110), mirroring app/services/warmup.py
// (TIER_ORDER, WARMUP_SCHEDULES, _cumulative_days, advance_tier_if_due).
//
// An account advances fresh->basic->intermediate->ready, one step at a time, and only
// once it has spent the full cumulative day budget for its current tier. The headline
// invariant `inv_no_premature` says an account is never at a tier it hasn't earned the
// days for — random `quint run` finds a violation the moment the day-budget guard is
// removed from `promote`.
//
// quint run warmup_tiers.qnt --invariant=inv_no_premature --max-steps=40 --max-samples=20000
// quint test warmup_tiers.qnt --match "_test$"
module warmup_tiers {
  pure val TIER_ORDER = ["fresh", "basic", "intermediate", "ready"]
  pure val TIER_IDX = Map("fresh" -> 0, "basic" -> 1, "intermediate" -> 2, "ready" -> 3)
  pure val NEXT_TIER = Map(
    "fresh" -> "basic", "basic" -> "intermediate",
    "intermediate" -> "ready", "ready" -> "ready"
  )

  // safety_defaults.WARMUP_SCHEDULES — per-tier `days` per use_case.
  pure val TIER_DAYS = Map(
    "reactions"   -> Map("fresh" -> 1, "basic" -> 2,  "intermediate" -> 2,  "ready" -> 2),
    "join_groups" -> Map("fresh" -> 2, "basic" -> 4,  "intermediate" -> 4,  "ready" -> 4),
    "cold_dm"     -> Map("fresh" -> 5, "basic" -> 8,  "intermediate" -> 10, "ready" -> 7),
    "inviting"    -> Map("fresh" -> 7, "basic" -> 12, "intermediate" -> 14, "ready" -> 12)
  )

  // _cumulative_days: sum of each tier's `days` from fresh up to and including throughTier.
  pure def cumulativeDays(uc: str, throughTier: str): int =
    TIER_ORDER.foldl(0, (acc, t) =>
      if (TIER_IDX.get(t) <= TIER_IDX.get(throughTier)) acc + TIER_DAYS.get(uc).get(t) else acc)

  pure val ACCOUNTS = Set("a1", "a2")
  pure val USE_CASE = Map("a1" -> "cold_dm", "a2" -> "reactions")

  // ---- state ----
  var tier: str -> str
  var warmupDay: str -> int

  action init = all {
    tier' = ACCOUNTS.mapBy(_ => "fresh"),
    warmupDay' = ACCOUNTS.mapBy(_ => 0),
  }

  action advanceDay(a: str): bool = all {
    warmupDay' = warmupDay.set(a, warmupDay.get(a) + 1),
    tier' = tier,
  }

  // advance_tier_if_due: only when the full cumulative day budget for the current tier
  // is spent, and never past ready.
  action promote(a: str): bool = all {
    tier.get(a) != "ready",
    warmupDay.get(a) >= cumulativeDays(USE_CASE.get(a), tier.get(a)),
    tier' = tier.set(a, NEXT_TIER.get(tier.get(a))),
    warmupDay' = warmupDay,
  }

  action step = any {
    { nondet a = ACCOUNTS.oneOf() advanceDay(a) },
    { nondet a = ACCOUNTS.oneOf() promote(a) },
  }

  // ---- invariant ----
  // To sit at tier T (index i>0) the account must have at least the cumulative days
  // required to COMPLETE T's predecessor — i.e. it was legitimately promoted into T.
  val inv_no_premature = ACCOUNTS.forall(a =>
    val i = TIER_IDX.get(tier.get(a))
    (i == 0) or (warmupDay.get(a) >= cumulativeDays(USE_CASE.get(a), TIER_ORDER.nth(i - 1))))

  // Tier index always within range (well-formedness).
  val inv_tier_valid = ACCOUNTS.forall(a => TIER_IDX.keys().contains(tier.get(a)))

  val inv_all = and { inv_no_premature, inv_tier_valid }

  // ---- run scenarios ----
  // cold_dm fresh needs 5 cumulative days; promoting on day 0 is blocked.
  run promote_needs_days_test =
    init
      .then(promote("a1"))
      .fail()

  // After exactly 5 days a1 (cold_dm) advances fresh->basic.
  run promote_after_days_test =
    init
      .then(5.reps(_ => advanceDay("a1")))
      .then(promote("a1"))
      .expect(tier.get("a1") == "basic")

  // Full ladder for a2 (reactions: 1/2/2/2 days; cumulative 1,3,5,7) reaches ready.
  run full_ladder_test =
    init
      .then(1.reps(_ => advanceDay("a2"))).then(promote("a2"))   // day 1  -> basic
      .then(2.reps(_ => advanceDay("a2"))).then(promote("a2"))   // day 3  -> intermediate
      .then(2.reps(_ => advanceDay("a2"))).then(promote("a2"))   // day 5  -> ready
      .expect(tier.get("a2") == "ready")
}
