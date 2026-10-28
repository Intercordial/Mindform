"""The scopes of the mind's Xirang key capabilities against the Lean golden set ([I-9], [X-40]).

`spec/lean/Mindform/Canon.lean` names the purposes of the three handles (`worldPurposes`, `landPurposes`,
`hostPurposes`); `lake exe golden` exports them as `scopes` of `testdata/lean_golden/canon_golden.json`.
`IdentityEnv.xirang_signers()` must mint exactly those.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from nacl.signing import SigningKey

from mindform.env.identity import IdentityEnv
from mindform.identity import DEFAULT_POLICY
from mindform.keys import Signer

GOLDEN = Path(__file__).resolve().parents[3] / "testdata" / "lean_golden" / "canon_golden.json"


def golden() -> dict[str, Any]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


@pytest.mark.spec("I-9")
@pytest.mark.spec("X-40")
def test_xirang_signer_scopes_match_lean():
    scopes = golden()["scopes"]
    env = IdentityEnv(Signer(SigningKey.generate(), DEFAULT_POLICY), "sora")
    xs = env.xirang_signers()
    assert xs.world.purposes == set(scopes["xirang"])
    assert xs.land.purposes == set(scopes["xirang_land"])
    assert xs.host.purposes == set(scopes["xirang_host"])
    assert not (xs.world.purposes & xs.land.purposes) and not (xs.world.purposes & xs.host.purposes)
    assert not (xs.land.purposes & xs.host.purposes)
