// -*- mode: quint -*-
// Anti-ring cross-pair graph for warmup (spec 003, FR-311).
//
// Models the directed WarmupCrossPair graph that app/services/warmup.py builds. A new
// cross-message edge source->target is admitted only when (a) the per-pair 48h cooldown
// has elapsed and (b) it would NOT close a ring — exactly mirroring `_would_form_ring`
// (BFS from target; if target can already reach source, adding source->target makes a
// cycle). The headline invariant is that the graph stays ACYCLIC (a forest/tree).
//
// Unlike the budget caps, this invariant is reachable by random simulation: with the
// guard removed, `quint run --invariant=inv_acyclic` finds a cycle in a few steps.
//
// quint typecheck anti_ring.qnt
// quint run anti_ring.qnt --invariant=inv_all --max-steps=30 --max-samples=20000
// quint test anti_ring.qnt --match "_test$"
module anti_ring {
  pure val NODES = Set("a1", "a2", "a3", "a4")
  pure val COOLDOWN = 2   // abstract "48 virtual h" in tick units

  // ---- directed-graph reachability (the BFS, as a pure fixpoint) ----
  pure def succs(n: str, edges: Set[(str, str)]): Set[str] =
    edges.filter(e => e._1 == n).map(e => e._2)

  pure def expand(seen: Set[str], edges: Set[(str, str)]): Set[str] =
    seen.union(seen.fold(Set(), (acc, n) => acc.union(succs(n, edges))))

  // |NODES| iterations of the monotone step reach the transitive closure.
  pure def reachable(start: str, edges: Set[(str, str)]): Set[str] =
    1.to(NODES.size()).fold(Set(start), (acc, _i) => expand(acc, edges))

  // Adding source->target closes a ring iff target can already reach source.
  pure def wouldFormRing(source: str, target: str, edges: Set[(str, str)]): bool =
    reachable(target, edges).contains(source)

  // ---- state ----
  var edges: Set[(str, str)]
  var cooldownUntil: (str, str) -> int
  var vclock: int

  action init = all {
    edges' = Set(),
    cooldownUntil' = tuples(NODES, NODES).mapBy(_ => 0),
    vclock' = 0,
  }

  action addEdge(s: str, t: str): bool = all {
    s != t,                                    // no self-pairs
    vclock >= cooldownUntil.get((s, t)),       // 48h per-pair cooldown elapsed
    not(wouldFormRing(s, t, edges)),           // anti-ring: never close a cycle
    edges' = edges.union(Set((s, t))),
    cooldownUntil' = cooldownUntil.set((s, t), vclock + COOLDOWN),
    vclock' = vclock,
  }

  action tick = all {
    vclock' = vclock + 1,
    edges' = edges, cooldownUntil' = cooldownUntil,
  }

  action step = any {
    { nondet s = NODES.oneOf() nondet t = NODES.oneOf() addEdge(s, t) },
    tick,
  }

  // ---- invariants ----
  // For every edge s->t, t must NOT reach s (else s->t->..->s is a cycle).
  val inv_acyclic = edges.forall(e => not(reachable(e._2, edges).contains(e._1)))
  val inv_no_self_loop = edges.forall(e => e._1 != e._2)

  val inv_all = and { inv_acyclic, inv_no_self_loop }

  // ---- run scenarios (quint test --match "_test$") ----
  // A ring-closing edge is rejected: a1->a2->a3, then a3->a1 would close the cycle.
  run antiring_rejects_cycle_test =
    init
      .then(addEdge("a1", "a2"))
      .then(addEdge("a2", "a3"))
      .then(addEdge("a3", "a1"))
      .fail()

  // A tree is fine: every edge admitted, graph stays acyclic.
  run antiring_allows_tree_test =
    init
      .then(addEdge("a1", "a2"))
      .then(addEdge("a1", "a3"))
      .then(addEdge("a2", "a4"))
      .expect(inv_acyclic)

  // Cooldown: re-messaging the same pair before COOLDOWN elapses is blocked.
  run cooldown_blocks_repeat_test =
    init
      .then(addEdge("a1", "a2"))
      .then(addEdge("a1", "a2"))
      .fail()

  // After COOLDOWN ticks the same pair may be messaged again.
  run cooldown_expires_test =
    init
      .then(addEdge("a1", "a2"))
      .then(tick).then(tick)
      .then(addEdge("a1", "a2"))
      .expect(inv_acyclic)
}
