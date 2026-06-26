// -*- mode: quint -*-
// Fleet safety / daily-budget / lifecycle state machine for kurigram_for_n8n (spec 003).
//
// This models the per-account safety gate that the single worker path
// (app/workers/base_task.run_task) enforces, with the daily-budget core mirroring
// app/services/budget.check_and_consume EXACTLY (same action names, same caps, same
// _aggregate_cap and decide() logic) so the MBT adapter can replay traces against the
// real Python and assert conformance.
//
// NB: "action" is a reserved Quint keyword, so the budget action-name parameter is `act`.
//
// Invariants (the payload — see plan.md):
//   inv_budget_per_account  consumed[(acc,act)] <= effective per-account cap
//   inv_budget_api / _net    aggregate counters never exceed the api_id / /24 cap
//   inv_banned_terminal      once banned, stays banned
//   inv_flood_idle           a flooded account is not mid-dispatch
//   (stricter-wins is encoded: a dispatch needs BOTH per-account AND aggregate headroom)
//
// quint typecheck fleet_safety.qnt
// quint run fleet_safety.qnt --invariant=inv_all --max-steps=40 --max-samples=20000
module fleet_safety {
  // ----------------------------------------------------------------- domain --
  type AccountId = str

  pure def imax(a: int, b: int): int = if (a > b) a else b
  pure def imin(a: int, b: int): int = if (a < b) a else b

  // Exact action keys used by the real budget code (suffix matters for the adapter).
  pure val ACTS = Set(
    "reactions_per_day", "messages_per_day", "joins_per_day",
    "invites_per_day", "resolves_per_day"
  )
  // budget.SENSITIVE_ACTIONS — only these carry api_id / /24 aggregates.
  pure val SENSITIVE = Set("messages_per_day", "joins_per_day", "invites_per_day")

  // safety_defaults.RATE_LIMITS — conservative (default) profile.
  pure val CONSERVATIVE = Map(
    "reactions"   -> Map("reactions_per_day" -> 50, "messages_per_day" -> 0,  "joins_per_day" -> 0,  "invites_per_day" -> 0,  "resolves_per_day" -> 100),
    "join_groups" -> Map("reactions_per_day" -> 30, "messages_per_day" -> 0,  "joins_per_day" -> 5,  "invites_per_day" -> 0,  "resolves_per_day" -> 100),
    "cold_dm"     -> Map("reactions_per_day" -> 30, "messages_per_day" -> 20, "joins_per_day" -> 0,  "invites_per_day" -> 0,  "resolves_per_day" -> 100),
    "inviting"    -> Map("reactions_per_day" -> 30, "messages_per_day" -> 10, "joins_per_day" -> 3,  "invites_per_day" -> 20, "resolves_per_day" -> 100)
  )
  // safety_defaults.RATE_LIMIT_PROFILES["mature"].
  pure val MATURE = Map(
    "reactions"   -> Map("reactions_per_day" -> 200, "messages_per_day" -> 0,  "joins_per_day" -> 0,  "invites_per_day" -> 0,  "resolves_per_day" -> 150),
    "join_groups" -> Map("reactions_per_day" -> 200, "messages_per_day" -> 0,  "joins_per_day" -> 30, "invites_per_day" -> 0,  "resolves_per_day" -> 150),
    "cold_dm"     -> Map("reactions_per_day" -> 150, "messages_per_day" -> 30, "joins_per_day" -> 0,  "invites_per_day" -> 0,  "resolves_per_day" -> 150),
    "inviting"    -> Map("reactions_per_day" -> 150, "messages_per_day" -> 15, "joins_per_day" -> 20, "invites_per_day" -> 40, "resolves_per_day" -> 150)
  )
  pure val PROFILES = Map("conservative" -> CONSERVATIVE, "mature" -> MATURE)

  // safety_defaults.PREMIUM_CEILINGS.
  pure val PREMIUM_CEILINGS = Map(
    "messages_per_day" -> 100, "invites_per_day" -> 70, "joins_per_day" -> 200,
    "reactions_per_day" -> 1000, "resolves_per_day" -> 200
  )

  pure val AGG_NUM = 6    // 0.6 as 6/10; round-half-up via (6*x + 5) / 10
  pure val AGG_DEN = 10

  // --------------------------------------------------------------- topology --
  // a1, a2 share api_id "apiX" and /24 "netX" (members=2 → aggregate bites);
  // a3 is alone on "apiY"/"netY". All conservative, non-premium.
  pure val ACCOUNTS = Set("a1", "a2", "a3")
  pure val USE_CASE = Map("a1" -> "cold_dm", "a2" -> "cold_dm", "a3" -> "inviting")
  pure val PROFILE  = Map("a1" -> "conservative", "a2" -> "conservative", "a3" -> "conservative")
  pure val PREMIUM  = Map("a1" -> false, "a2" -> false, "a3" -> false)
  pure val API_OF   = Map("a1" -> "apiX", "a2" -> "apiX", "a3" -> "apiY")
  pure val NET_OF   = Map("a1" -> "netX", "a2" -> "netX", "a3" -> "netY")

  pure val APIS = ACCOUNTS.map(a => API_OF.get(a))
  pure val NETS = ACCOUNTS.map(a => NET_OF.get(a))

  // ------------------------------------------------------ budget pure logic --
  // Mirrors budget.effective_cap / apply_premium / _aggregate_cap / decide.
  pure def rateLimitFor(profile: str, uc: str, act: str): int =
    PROFILES.get(profile).get(uc).get(act)

  pure def applyPremium(act: str, base: int, prem: bool): int =
    if (not(prem)) base
    else if (PREMIUM_CEILINGS.keys().contains(act)) imin(base * 2, PREMIUM_CEILINGS.get(act))
    else base * 2

  pure def effCap(acc: AccountId, act: str): int =
    applyPremium(act, rateLimitFor(PROFILE.get(acc), USE_CASE.get(acc), act), PREMIUM.get(acc))

  pure def membersOfApi(api: str): int = ACCOUNTS.filter(a => API_OF.get(a) == api).size()
  pure def membersOfNet(net: str): int = ACCOUNTS.filter(a => NET_OF.get(a) == net).size()

  // _aggregate_cap: max(per_account, round(0.6 * per_account * max(1, members)))
  pure def aggCap(profile: str, uc: str, act: str, members: int): int =
    val per = rateLimitFor(profile, uc, act)
    val scaled = (AGG_NUM * per * imax(1, members) + 5) / AGG_DEN
    imax(per, scaled)

  // The loosest aggregate cap any member of this api/net would compute (sound upper
  // bound for the shared counter; in a homogeneous cohort it is the single value).
  pure def apiCapMax(api: str, act: str): int =
    ACCOUNTS.filter(a => API_OF.get(a) == api)
            .map(a => aggCap(PROFILE.get(a), USE_CASE.get(a), act, membersOfApi(api)))
            .fold(0, (m, x) => imax(m, x))
  pure def netCapMax(net: str, act: str): int =
    ACCOUNTS.filter(a => NET_OF.get(a) == net)
            .map(a => aggCap(PROFILE.get(a), USE_CASE.get(a), act, membersOfNet(net)))
            .fold(0, (m, x) => imax(m, x))

  // ------------------------------------------------------------------ state --
  var status: AccountId -> str          // warmup | active | sleeping | flood | banned
  var inFlight: AccountId -> bool        // FIFO advisory-lock claim (at most one task/account)
  var floodUntil: AccountId -> int       // virtual time the FloodWait expires
  var consumedAcct: (AccountId, str) -> int
  var consumedApi: (str, str) -> int
  var consumedNet: (str, str) -> int
  var clock: int                         // virtual time, in abstract ticks
  var bannedOnce: Set[AccountId]         // ghost: every account ever banned

  action init = all {
    status' = ACCOUNTS.mapBy(_ => "active"),
    inFlight' = ACCOUNTS.mapBy(_ => false),
    floodUntil' = ACCOUNTS.mapBy(_ => 0),
    consumedAcct' = tuples(ACCOUNTS, ACTS).mapBy(_ => 0),
    consumedApi' = tuples(APIS, ACTS).mapBy(_ => 0),
    consumedNet' = tuples(NETS, ACTS).mapBy(_ => 0),
    clock' = 0,
    bannedOnce' = Set(),
  }

  // ---------------------------------------------------------------- actions --
  // The worker dispatch: all gates + budget consume, mirroring run_task.
  action dispatch(acc: AccountId, act: str): bool =
    val api = API_OF.get(acc)
    val net = NET_OF.get(acc)
    val sensitive = SENSITIVE.contains(act)
    val per = effCap(acc, act)
    val perRem = per - consumedAcct.get((acc, act))
    val apiRem = aggCap(PROFILE.get(acc), USE_CASE.get(acc), act, membersOfApi(api)) - consumedApi.get((api, act))
    val netRem = aggCap(PROFILE.get(acc), USE_CASE.get(acc), act, membersOfNet(net)) - consumedNet.get((net, act))
    val aggOk = not(sensitive) or (apiRem > 0 and netRem > 0)
    all {
      status.get(acc) == "active",       // prepare gate: only active accounts act
      not(inFlight.get(acc)),            // FIFO: no second task while one in flight
      clock >= floodUntil.get(acc),      // flood gate
      per > 0,                           // action allowed by profile
      perRem > 0,                        // per-account headroom (stricter-wins #1)
      aggOk,                             // aggregate headroom (stricter-wins #2)
      consumedAcct' = consumedAcct.set((acc, act), consumedAcct.get((acc, act)) + 1),
      consumedApi' = if (sensitive) consumedApi.set((api, act), consumedApi.get((api, act)) + 1) else consumedApi,
      consumedNet' = if (sensitive) consumedNet.set((net, act), consumedNet.get((net, act)) + 1) else consumedNet,
      inFlight' = inFlight.set(acc, true),
      status' = status, floodUntil' = floodUntil, clock' = clock, bannedOnce' = bannedOnce,
    }

  action complete(acc: AccountId): bool = all {
    inFlight.get(acc),
    inFlight' = inFlight.set(acc, false),
    status' = status, floodUntil' = floodUntil, clock' = clock,
    consumedAcct' = consumedAcct, consumedApi' = consumedApi, consumedNet' = consumedNet,
    bannedOnce' = bannedOnce,
  }

  action floodHit(acc: AccountId, n: int): bool = all {
    status.get(acc) == "active",
    status' = status.set(acc, "flood"),
    floodUntil' = floodUntil.set(acc, clock + n),
    inFlight' = inFlight.set(acc, false),
    consumedAcct' = consumedAcct, consumedApi' = consumedApi, consumedNet' = consumedNet,
    clock' = clock, bannedOnce' = bannedOnce,
  }

  action recoverFlood(acc: AccountId): bool = all {
    status.get(acc) == "flood",
    clock >= floodUntil.get(acc),
    status' = status.set(acc, "active"),
    inFlight' = inFlight, floodUntil' = floodUntil, clock' = clock,
    consumedAcct' = consumedAcct, consumedApi' = consumedApi, consumedNet' = consumedNet,
    bannedOnce' = bannedOnce,
  }

  action ban(acc: AccountId): bool = all {
    status.get(acc) != "banned",
    status' = status.set(acc, "banned"),
    bannedOnce' = bannedOnce.union(Set(acc)),
    inFlight' = inFlight.set(acc, false),
    floodUntil' = floodUntil, clock' = clock,
    consumedAcct' = consumedAcct, consumedApi' = consumedApi, consumedNet' = consumedNet,
  }

  // Virtual midnight: every daily counter expires (Redis TTL) → resets to 0.
  action midnight = all {
    consumedAcct' = tuples(ACCOUNTS, ACTS).mapBy(_ => 0),
    consumedApi' = tuples(APIS, ACTS).mapBy(_ => 0),
    consumedNet' = tuples(NETS, ACTS).mapBy(_ => 0),
    clock' = clock + 1,
    status' = status, inFlight' = inFlight, floodUntil' = floodUntil, bannedOnce' = bannedOnce,
  }

  action tick = all {
    clock' = clock + 1,
    status' = status, inFlight' = inFlight, floodUntil' = floodUntil,
    consumedAcct' = consumedAcct, consumedApi' = consumedApi, consumedNet' = consumedNet,
    bannedOnce' = bannedOnce,
  }

  action dispatchStep = {
    nondet acc = ACCOUNTS.oneOf()
    nondet act = ACTS.oneOf()
    dispatch(acc, act)
  }
  action completeStep = { nondet acc = ACCOUNTS.oneOf() complete(acc) }
  action floodStep = {
    nondet acc = ACCOUNTS.oneOf()
    nondet n = 1.to(3).oneOf()
    floodHit(acc, n)
  }
  action recoverStep = { nondet acc = ACCOUNTS.oneOf() recoverFlood(acc) }
  action banStep = { nondet acc = ACCOUNTS.oneOf() ban(acc) }

  action step = any {
    dispatchStep,
    completeStep,
    floodStep,
    recoverStep,
    banStep,
    midnight,
    tick,
  }

  // --------------------------------------------------------------- invariants --
  val inv_budget_per_account =
    tuples(ACCOUNTS, ACTS).forall(p => consumedAcct.get(p) <= effCap(p._1, p._2))

  val inv_budget_api =
    tuples(APIS, SENSITIVE).forall(p => consumedApi.get(p) <= apiCapMax(p._1, p._2))

  val inv_budget_net =
    tuples(NETS, SENSITIVE).forall(p => consumedNet.get(p) <= netCapMax(p._1, p._2))

  val inv_banned_terminal = bannedOnce.forall(a => status.get(a) == "banned")

  val inv_flood_idle =
    ACCOUNTS.forall(a => (status.get(a) == "flood") implies not(inFlight.get(a)))

  val inv_all = and {
    inv_budget_per_account,
    inv_budget_api,
    inv_budget_net,
    inv_banned_terminal,
    inv_flood_idle,
  }

  // ------------------------------------------------------------- run scenarios --
  // Deterministic proofs that the gates are load-bearing (quint test). Each PASSES on
  // this spec and FAILS on a spec with the corresponding guard removed — so the
  // invariants are not vacuous even though random `quint run` can't reach the high caps.

  // FIFO: a second dispatch before completing the first is disabled (FR-021).
  run fifo_single_inflight_test =
    init
      .then(dispatch("a1", "messages_per_day"))
      .then(dispatch("a1", "messages_per_day"))
      .fail()

  // The daily cap is load-bearing: a3 (inviting) joins cap = 3; the 4th is blocked.
  run cap_blocks_overage_test =
    init
      .then(dispatch("a3", "joins_per_day")).then(complete("a3"))
      .then(dispatch("a3", "joins_per_day")).then(complete("a3"))
      .then(dispatch("a3", "joins_per_day")).then(complete("a3"))
      .expect(consumedAcct.get(("a3", "joins_per_day")) == 3)
      .then(dispatch("a3", "joins_per_day"))
      .fail()

  // Virtual midnight resets the daily counter (Redis TTL expiry).
  run midnight_resets_test =
    init
      .then(dispatch("a3", "joins_per_day")).then(complete("a3"))
      .expect(consumedAcct.get(("a3", "joins_per_day")) == 1)
      .then(midnight)
      .expect(consumedAcct.get(("a3", "joins_per_day")) == 0)

  // Ban is terminal: a banned account cannot dispatch again.
  run ban_is_terminal_test =
    init
      .then(ban("a1"))
      .then(dispatch("a1", "messages_per_day"))
      .fail()
}
