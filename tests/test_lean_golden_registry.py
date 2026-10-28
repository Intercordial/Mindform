"""The registry state machine against the Lean golden set [X-9]..[X-14], [X-32], [X-37], [X-38].

`spec/lean/Mindform/Xirang/Registry.lean` is normative; `testdata/lean_golden/registry_golden.json` is the log it
computed (`lake exe golden`): a genesis over the deterministic test keys of `tests/xirang/test_records.py`, a
scripted sequence of records (every type, every rejection code) with the outcome of each step and the digest of the
state after it, and the final state. Python's `RegistryState` must take every step the same way.

Signatures: Lean holds no keys, so a golden record carries a stand-in. `valid_sig` means "signed by the record's
signer": this test re-signs such records with the named test key (and a `certify` record's `consent` with its agent's
key) before replaying; `forged_sig` (well formed, never verifies) and everything else is replayed as it is.
"""

# After the workspace move: `from mindform import canon` (packages/kit); `from xirang import records`,
# `from xirang.records import Rejected, sign_record`, `from xirang.registry import Genesis, RegistryState` and
# `key` from `xirang_tests.test_records` (packages/xirang).

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from mindform.xirang import canon, records
from mindform.xirang.canon import ScopedSigner
from mindform.xirang.records import Rejected, sign_record
from mindform.xirang.registry import Genesis, RegistryState
from tests.xirang.test_records import key

GOLDEN = Path(__file__).resolve().parents[1] / "testdata" / "lean_golden" / "registry_golden.json"


def golden() -> dict[str, Any]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


async def realistic(record: Any, g: dict[str, Any], by_key: dict[str, ScopedSigner]) -> Any:
    """The record with the golden's stand-in signatures replaced by real ones."""
    if not isinstance(record, dict):
        return record
    r = copy.deepcopy(record)
    if r.get("type") == "certify" and r.get("consent") == g["valid_sig"] and r.get("agent") in by_key:
        agent = by_key[r["agent"]]
        cert = {
            "agent": agent.public_key,
            "operator": r.get("signer"),
            "issued": r.get("issued"),
            "expires": r.get("expires"),
        }
        r["consent"] = await canon.sign(agent, "cert", cert)
    if r.get("sig") == g["valid_sig"] and r.get("signer") in by_key and "seq" in r:
        r = await sign_record(by_key[r["signer"]], r, r["seq"])
    return r


def test_constants_match_lean():
    g = golden()
    assert g["codes"] == list(records.CODES)
    assert g["reasons"] == list(records.REASONS)
    assert g["probe_codes"] == list(records.PROBE_CODES)
    limits = g["limits"]
    assert limits["max_record_bytes"] == records.MAX_RECORD_BYTES
    assert limits["max_endpoint_bytes"] == records.MAX_ENDPOINT_BYTES
    assert limits["max_cert_s"] == records.MAX_CERT_S
    assert limits["plot_limit"] == 2**31
    for name, public_key in g["keys"].items():  # the keys Lean embeds are the deterministic test keys
        assert key(name).public_key == public_key, name
    assert records.valid_sig(g["valid_sig"]) and records.valid_sig(g["forged_sig"])


@pytest.mark.spec("X-2")
@pytest.mark.spec("X-7")
@pytest.mark.spec("X-9")
@pytest.mark.spec("X-10")
@pytest.mark.spec("X-11")
@pytest.mark.spec("X-12")
@pytest.mark.spec("X-13")
@pytest.mark.spec("X-14")
@pytest.mark.spec("X-32")
@pytest.mark.spec("X-37")
@pytest.mark.spec("X-38")
async def test_replay_matches_lean_step_by_step():
    g = golden()
    by_key = {public_key: key(name) for name, public_key in g["keys"].items()}
    genesis = Genesis.parse(g["genesis"])
    assert genesis.world == g["world"]
    state = RegistryState.initial(genesis)
    assert len(g["steps"]) >= 100
    seen_codes: set[str] = set()
    seen_types: set[str] = set()
    for i, step in enumerate(g["steps"]):
        record = await realistic(step["record"], g, by_key)
        before = state.dump()
        try:
            state.apply(record, state.height + 1, step["time"])
            outcome: tuple[str, str | None] = ("accepted", None)
            seen_types.add(record["type"])
        except Rejected as e:
            outcome = ("rejected", e.code)
            seen_codes.add(e.code)
            assert state.dump() == before  # a rejected record changes nothing [X-10]
        assert outcome == (step["outcome"], step["code"]), (i, step["note"], outcome)
        assert state.height == step["height"], (i, step["note"])
        assert canon.digest(state.dump()) == step["state_digest"], (i, step["note"], state.dump())
    assert state.dump() == g["final"]
    assert seen_codes == set(records.CODES)
    assert seen_types == set(records.TYPES)
