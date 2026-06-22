"""Stdlib-only reader for Quint's Informal Trace Format (ITF) export.

Decodes the tagged ITF values (`{"#bigint": "42"}`, `{"#map": [...]}`,
`{"#tup": [...]}`, `{"#set": [...]}`, and option `{"tag": "Some"|"None", ...}`)
into plain Python so the conformance harness can compare a trace state against the
real budget service. See the quint-usage skill, reference/mbt-python.md.
"""
from __future__ import annotations

import json


def _decode(v):
    if isinstance(v, dict):
        if "#bigint" in v:
            return int(v["#bigint"])
        if "#map" in v:
            return {_decode(k): _decode(val) for k, val in v["#map"]}
        if "#tup" in v:
            return tuple(_decode(x) for x in v["#tup"])
        if "#set" in v:
            return frozenset(_decode(x) for x in v["#set"])
        if "tag" in v and "value" in v:  # option type
            return _decode(v["value"]) if v.get("tag") == "Some" else None
        return {k: _decode(val) for k, val in v.items()}
    return v


def load_states(path: str) -> list[dict]:
    """Return the trace as a list of states; each state is var-name -> decoded value.

    `mbt::actionTaken` (the action that produced the state) and `mbt::nondetPicks`
    (the chosen args, option-decoded to value-or-None) are kept; ITF `#meta` is dropped.
    """
    with open(path, encoding="utf-8") as f:
        trace = json.load(f)
    states = []
    for st in trace["states"]:
        states.append({k: _decode(val) for k, val in st.items() if not k.startswith("#")})
    return states
