"""Local deployment of Xirang: plot templates, the owner's and the prober's keys, the genesis, the steward's
documents, the house's land and the minds' certificates (design M7 1, 11).

A template (`world/plots/<name>.json`; scripts/convert_studio.py made the first ones from the M6 layout, which is
gone: they are the source now) is plot information without plot, holder, version or signatures;
`plot_from_template` makes it the content of a plot, with every element definition signed by its author.

A house deploys in two steps, because the genesis names the endpoint of (0, 0) and the endpoint is known only once
the plot server has bound its port:

1. `ensure_genesis(root, steward, prober, endpoint)` (offline, before the registry node): writes
   `var/xirang/genesis.json` once, with every parameter written out and `local: true`; afterwards it is read as is.
2. `ensure_records(registry, plot_server, owner, template_dir)` (once the node and the plot server run): publishes
   the standard vocabulary when `xirang/std` grew (append-only: a published kind never changes [X-38]), an empty
   denylist on the first deployment, claims (1, 0), points the owner's plots at the plot server's current endpoint,
   restores them if they lapsed while the house was down (within the grace period), and seeds the plots that have
   no content yet.

The owner key (`var/owner/keystore/identity.key`) is the steward, the holder of (0, 0) and (1, 0) and the operator of
the house's minds; it is loaded with the policy {"*": "auto"} (the house's own key: nobody to ask) and used only
through capabilities scoped by purpose (`OwnerSigners`, design 0.3). The prober key
(`var/xirang/registry/keystore/identity.key`) is named in the genesis and signs probe sessions and lapses.
A mind's certificate is issued by the owner's `operator` capability; the `certify` record that registers it
carries the mind's own consent (`certify`).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time as _time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mindform import canon
from mindform.canon import ScopedSigner
from mindform.keys import KEY_FILE, Signer
from mindform.xirang import protocol, records, vocab
from mindform.xirang.geometry import Plot, plot_key
from mindform.xirang.plotinfo import PlotInfo, sign_element
from mindform.xirang.registry import Genesis, make_genesis
from mindform.xirang.vocab import sign_kind

if TYPE_CHECKING:
    from mindform.xirang.plotserver import PlotServer
    from mindform.xirang.regclient import RegistryClient

log = logging.getLogger("mindform.xirang.seed")

TEMPLATES = {(0, 0): "house", (1, 0): "meadow"}  # the plots a local deployment seeds, and with what
GENESIS_FILE = "genesis.json"
# agent certificates the house issues: a session's certificate is fixed when it authenticates, and a mind cannot
# re-consent while it runs, so a short certificate would turn the house's own minds into visitors of their home
# (and lock them out on the next reconnect) after that many days of uptime; every `up` issues a fresh one
CERT_DAYS = 365
RENEW_WITHIN_S = 7 * 86400  # a registered certification closer than this to its end is renewed
SUBMIT_TIMEOUT_S = 10.0
AUTO = {"*": "auto"}  # the house's own keys: every capability signs without asking


class DeployError(RuntimeError):
    """The local deployment cannot go on (a genesis of other keys, a changed standard kind, ...)."""


class VocabChanged(DeployError):
    """A standard kind changed after it was published: published kinds never change [X-38]."""


def load_template(name: str, directory: Path) -> dict[str, Any]:
    """A plot template by name ('house', 'meadow') from `directory` (the world instance's templates: the
    repository's `world/plots/`, which the house passes)."""
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9_]{1,40}", name):
        raise ValueError(f"not a template name: {name!r}")
    return json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))


async def plot_from_template(
    template: dict[str, Any],
    plot: Sequence[int],
    holder_key: str,
    author: ScopedSigner,
    utc_offset: int | None = None,
) -> PlotInfo:
    """The template as the information of `plot` held by `holder_key`, version 0: every element definition is
    signed by `author` (purpose `element`), and so is any plot kind that is not signed yet (purpose `kind`).
    `utc_offset` (minutes) overrides the template's."""
    info = canon.normalize({k: v for k, v in template.items() if k not in ("plot", "holder", "version")})
    info["plot"] = [int(plot[0]), int(plot[1])]
    info["holder"] = holder_key
    info["version"] = 0
    if utc_offset is not None:
        info["utc_offset"] = int(utc_offset)
    info.setdefault("utc_offset", 0)
    for name in ("kinds", "assets", "grants"):
        info.setdefault(name, [])
    info["kinds"] = [k if "sig" in k else await sign_kind(author, k) for k in info["kinds"]]
    info["elements"] = [await sign_element(author, el) for el in info.get("elements", [])]
    return info


# ---- keys -------------------------------------------------------------------------------------------------------
def load_key(keystore: Path) -> Signer:
    """The key in `keystore` (generated on first use: 0600, directory 0700), with the policy {"*": "auto"}."""
    if not (keystore / KEY_FILE).exists():
        Signer.generate(keystore)
    return Signer.load(keystore, AUTO)


@dataclass(frozen=True)
class OwnerSigners:
    """The owner key's capabilities in a local house (design 0.3); each signs its purposes and nothing else."""

    key: str
    steward: ScopedSigner  # record, vocab, denylist: the steward's documents and sanctions
    holder: ScopedSigner  # record, grant, snapshot, element, kind, asset: the land of (0, 0) and (1, 0)
    operator: ScopedSigner  # cert, record: the minds' certificates and their certify records
    viewer: ScopedSigner  # action, session: the owner's window (the Gateway signs for the owner's viewer [X-8])
    modules: ScopedSigner  # module_package, module_index: the module packages the owner publishes (modpkg.py)


def owner_signers(signer: Signer) -> OwnerSigners:
    def scoped(caller: str, *purposes: str) -> ScopedSigner:
        return ScopedSigner(signer.handle(caller), set(purposes))

    return OwnerSigners(
        key=signer.public_key,
        steward=scoped("steward", "record", "vocab", "denylist"),
        holder=scoped("holder", "record", "grant", "snapshot", "element", "kind", "asset"),
        operator=scoped("operator", "cert", "record"),
        viewer=scoped("viewer", "action", "session"),
        modules=scoped("modules", "module_package", "module_index"),
    )


def prober_signer(signer: Signer) -> ScopedSigner:
    """The genesis prober's capability: probe sessions and lapse records."""
    return ScopedSigner(signer.handle("prober"), {"session", "record"})


# ---- genesis ----------------------------------------------------------------------------------------------------
def ensure_genesis(
    root: Path, steward_pub: str, prober_pub: str, plot_endpoint: str, *, time: int | None = None
) -> dict[str, Any]:
    """The genesis of the local world at `root/genesis.json`: written once (every parameter explicit, `local: true`,
    (0, 0) at `plot_endpoint`, `time` or now), then read as it is. A stored genesis of other steward or prober keys
    is an error (the keys were replaced: this is no longer the same world)."""
    path = Path(root) / GENESIS_FILE
    if path.exists():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            genesis = Genesis.parse(doc)
        except (OSError, ValueError) as e:
            raise DeployError(f"{path}: not a valid genesis ({e})") from e
        if genesis.steward != steward_pub or genesis.prober != prober_pub:
            raise DeployError(
                f"{path} names other steward or prober keys than var/owner/keystore and "
                "var/xirang/registry/keystore hold: restore those key files (a new key is another world)"
            )
        return doc
    doc = make_genesis(steward_pub, prober_pub, plot_endpoint, time=int(_time.time() if time is None else time))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    log.info("wrote the genesis of world %s to %s", Genesis.parse(doc).world, path)
    return doc


# ---- records ----------------------------------------------------------------------------------------------------
async def submit(registry: RegistryClient, signer: ScopedSigner, type: str, **fields: Any) -> dict[str, Any]:
    """Sign a record with the signer's next seq, submit it and wait until the replica applied it (Rejected)."""
    assert registry.world is not None
    record = records.make(type, world=registry.world, **fields)
    record = await records.sign_record(signer, record, registry.next_seq(signer.public_key))
    entry = await registry.submit(record)
    await registry.until_height(entry["height"], SUBMIT_TIMEOUT_S)
    return entry


async def ensure_vocab(
    registry: RegistryClient, steward: ScopedSigner, kinds: Sequence[Mapping[str, Any]] | None = None
) -> int:
    """Publish the standard kinds (`world/vocab/std` unless given) if the published vocabulary lacks some; returns
    the published version. The vocabulary only grows [X-38]: kinds published before and no longer in the directory
    are kept, and a kind whose definition changed since it was published stops the deployment (VocabChanged)."""
    assert registry.state is not None
    kinds = [canon.normalize(dict(k)) for k in (kinds if kinds is not None else vocab.std_kinds())]
    published = registry.state.docs.get("vocab")
    old: dict[str, Any] | None = None
    if published is not None:
        old = await registry.doc("vocab")
        if old is None or not vocab.verify_vocab(old, steward.public_key) or vocab.doc_hash(old) != published[1]:
            raise DeployError("the published vocabulary cannot be fetched from the registry or does not verify")
    have = {k["id"]: k for k in (old["kinds"] if old else [])}
    changed = sorted(k["id"] for k in kinds if k["id"] in have and canon.canonical(have[k["id"]]) != canon.canonical(k))
    if changed:
        raise VocabChanged(
            f"the standard kinds {', '.join(changed)} changed since they were published (world/vocab/std); a "
            "published kind never changes [X-38]: give each changed kind a new id (e.g. std/<name>@2, in a file of "
            "its own) and keep the published @N as it was"
        )
    new = [k for k in kinds if k["id"] not in have]
    if old is not None and not new:
        return int(old["version"])
    version = int(old["version"]) + 1 if old is not None else 1
    doc = await vocab.make_vocab([*have.values(), *new], version, steward)
    if old is not None:
        vocab.check_successor(old, doc)
    digest = await registry.put_doc(doc)
    await submit(registry, steward, "publish", doc="vocab", version=version, hash=digest)
    log.info("published vocabulary version %d (%d new kinds)", version, len(new))
    return version


async def ensure_records(
    registry: RegistryClient,
    plot_server: PlotServer,
    owner: OwnerSigners,
    template_dir: Path,
    templates: Mapping[Plot, str] | None = None,
    utc_offset: int | None = None,
) -> None:
    """Bring the registry and the plot server in line with the local deployment (idempotent; design 1):
    vocabulary, denylist, the claim of (1, 0), endpoints and restores of the owner's plots, seeded content.
    With `utc_offset` (minutes: the owner's time zone), the owner's served plots are seeded in it and kept in it,
    so the sky over the owner's home is the owner's day and night."""
    state = registry.state
    assert state is not None and registry.world is not None
    templates = dict(TEMPLATES if templates is None else templates)
    endpoint = plot_server.endpoint
    await ensure_vocab(registry, owner.steward)
    if "denylist" not in state.docs:
        doc = await vocab.make_denylist(1, owner.steward)
        digest = await registry.put_doc(doc)
        await submit(registry, owner.steward, "publish", doc="denylist", version=1, hash=digest)
    for plot in sorted(templates):
        now = int(registry.clock.now())
        status = state.status(plot, now)
        entry = state.plots.get(plot)
        if status == "free":
            await submit(registry, owner.holder, "claim", plot=list(plot), endpoint=endpoint)
        elif status == "ruin_grace" and entry is not None and entry.holder == owner.key:
            # the house was down for the whole lapse window: take the land back while it may ([X-12])
            await submit(registry, owner.holder, "restore", plot=list(plot), endpoint=endpoint)
        elif status != "live" or entry is None or entry.holder != owner.key:
            log.warning("plot %s is not the owner's (%s); it is not seeded", plot_key(plot), status)
    for plot in state.holdings(owner.key):
        if state.plots[plot].endpoint != endpoint:
            await submit(registry, owner.holder, "update", plot=list(plot), endpoint=endpoint)
    await plot_server.sync()
    for plot, name in sorted(templates.items()):
        entry = state.plots.get(plot)
        if entry is not None and entry.status == "live" and entry.holder == owner.key:
            if await plot_server.seed(plot, load_template(name, template_dir), owner.holder, utc_offset):
                log.info("seeded plot %s from %s.json", plot_key(plot), name)
    if utc_offset is not None:
        for plot in sorted(state.holdings(owner.key)):
            await plot_server.set_utc_offset(plot, utc_offset)


# ---- certificates [X-7] ----------------------------------------------------------------------------------------
async def house_cert(operator: ScopedSigner, agent_key: str, now: float) -> dict[str, Any]:
    """The agent certificate the house issues a mind of its owner: valid from `now` for CERT_DAYS."""
    return await protocol.issue_cert(operator, agent_key, now, CERT_DAYS)


async def certify(
    registry: RegistryClient, operator: ScopedSigner, cert: Mapping[str, Any], consent: str
) -> dict[str, Any] | None:
    """Register `cert` (issued by `operator`) with the agent's `consent` (its `cert` signature over the
    certificate's payload) as a `certify` record. Skipped (None) while the registry already holds a certification
    of the agent by this operator that ends no earlier than RENEW_WITHIN_S before the certificate does.
    Raises ValueError for a certificate of another operator or a consent that does not verify, Rejected if the
    registry refuses the record."""
    state = registry.state
    assert state is not None
    agent, issued, expires = cert.get("agent"), cert.get("issued"), cert.get("expires")
    if cert.get("operator") != operator.public_key or not protocol.check_cert(dict(cert), str(agent), issued or 0):
        raise ValueError("not a certificate issued by this operator")
    if not canon.check(str(agent), "cert", protocol.cert_payload(str(agent), operator.public_key, issued, expires),
                       consent):  # fmt: skip
        raise ValueError("the agent's consent does not verify")
    known = state.agents.get(str(agent))
    if known is not None and known[0] == operator.public_key and known[1] >= int(expires) - RENEW_WITHIN_S:
        return None
    return await submit(registry, operator, "certify", agent=agent, issued=issued, expires=expires, consent=consent)
