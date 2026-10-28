"""The registry: genesis and the deterministic state machine over the log of records ([X-9]..[X-14]).

The state depends on nothing but the genesis and the ordered records, each with the height and the time the log
assigned to it ([X-9]): `RegistryState.replay(genesis, entries)` rebuilds exactly what the node, and every replica
fed by it, holds. A record changes the state only if it passes every check, in this order ([X-10]):

1. malformed (the grammar of `records.py`)   2. wrong_world   3. bad_signature   4. suspended (the signer, or the
operator of a certified agent)   5. stale_seq   6. rate_limited   7. not_entitled / invalid (the rules below)

No record lets anyone, the steward included, take a live plot from its holder ([X-14]): only the holder transfers
(and only to a key that accepts) or releases, and only the genesis prober signs a lapse, with evidence that the plot
was not served for the whole lapse window since its tenure began or was last unfrozen. Suspensions freeze both the
lapse clock and the opening of ruins.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from mindform import canon
from mindform.xirang import records
from mindform.xirang.geometry import PLOT_EDGE, Plot, as_plot, is_plot, neighbours, plot_key
from mindform.xirang.records import FAILURE_CODES, Rejected

__all__ = ["DEFAULT_PARAMS", "Genesis", "GenesisError", "PlotEntry", "RegistryState", "Rejected", "make_genesis"]

HOUR = 3600
DEFAULT_PARAMS: dict[str, int] = {
    "plot_edge": PLOT_EDGE,
    "records_per_hour": 30,
    "claims_per_hour": 600,
    "offer_s": 7 * 86400,
    "probe_s": HOUR,
    "lapse_s": 7 * 86400,
    "grace_s": 30 * 86400,
    "elements": 4096,
    "info_bytes": 1048576,
    "state_bytes": 4096,
    "states_bytes": 1048576,
    "script_ms": 50,
    "script_bytes": 16777216,
    "script_events": 8,
    "script_messages": 8,
    "script_depth": 4,
    "asset_file_bytes": 16777216,
    "asset_plot_bytes": 134217728,
}
GENESIS_FIELDS = frozenset({"xirang", "steward", "prober", "time", "params", "plots"})  # plus the optional "local"
GENESIS_PLOT = (0, 0)


class GenesisError(ValueError):
    pass


@dataclass(frozen=True)
class Genesis:
    raw: dict[str, Any]  # the genesis document as given (normalized)
    world: str  # digest(genesis)[:16]
    steward: str
    prober: str
    time: int
    local: bool  # loopback and private endpoints allowed (a local deployment)
    params: dict[str, int]
    plots: tuple[tuple[Plot, str], ...]  # (plot, endpoint) of the steward's genesis plots

    @classmethod
    def parse(cls, doc: Any) -> Genesis:
        """Validate a genesis document (GenesisError if it is not one)."""
        if isinstance(doc, Genesis):
            return doc
        try:
            raw = canon.normalize(doc)
        except canon.CanonError as e:
            raise GenesisError(f"genesis: {e}") from e
        if not isinstance(raw, dict):
            raise GenesisError("genesis must be a JSON object")
        keys = set(raw)
        if not GENESIS_FIELDS <= keys or keys - GENESIS_FIELDS - {"local"}:
            raise GenesisError(f"genesis needs exactly the fields {sorted(GENESIS_FIELDS)} (and optionally local)")
        if raw["xirang"] != 1 or isinstance(raw["xirang"], bool):
            raise GenesisError("unsupported genesis version (xirang must be 1)")
        steward, prober = raw["steward"], raw["prober"]
        if not records.valid_key(steward) or not records.valid_key(prober):
            raise GenesisError("steward and prober must be Ed25519 public keys")
        if steward == prober:
            raise GenesisError("the steward and the prober must be different keys")
        if not records.valid_time(raw["time"]):
            raise GenesisError("genesis time must be a non-negative integer")
        local = raw.get("local", False)
        if not isinstance(local, bool):
            raise GenesisError("local must be true or false")
        params = raw["params"]
        if not isinstance(params, dict) or set(params) != set(DEFAULT_PARAMS):
            raise GenesisError(f"genesis params must be exactly {sorted(DEFAULT_PARAMS)}")
        for name, value in params.items():
            if not records.int_in(value, 1, canon.MAX_SAFE):
                raise GenesisError(f"genesis param {name} must be a positive integer")
        if params["plot_edge"] != PLOT_EDGE:
            raise GenesisError(f"plot_edge must be {PLOT_EDGE}")
        plots = raw["plots"]
        if not isinstance(plots, list) or len(plots) != 1 or not isinstance(plots[0], dict):
            raise GenesisError("genesis plots must hold exactly the plot (0, 0)")
        first = plots[0]
        if set(first) != {"plot", "endpoint"} or not is_plot(first["plot"]) or as_plot(first["plot"]) != GENESIS_PLOT:
            raise GenesisError("genesis plots must be [{plot: [0, 0], endpoint}]")
        problem = records.endpoint_problem(first["endpoint"], local)
        if problem:
            raise GenesisError(f"genesis endpoint: {problem}")
        return cls(
            raw=raw,
            world=canon.digest(raw)[:16],
            steward=steward,
            prober=prober,
            time=raw["time"],
            local=local,
            params=dict(params),
            plots=((GENESIS_PLOT, first["endpoint"]),),
        )


def make_genesis(
    steward: str, prober: str, endpoint: str, *, time: int, local: bool = True, params: dict[str, int] | None = None
) -> dict[str, Any]:
    """A genesis document with every parameter written out (`params` overrides some of the defaults)."""
    doc = {
        "xirang": 1,
        "steward": steward,
        "prober": prober,
        "time": int(time),
        "local": local,
        "params": {**DEFAULT_PARAMS, **(params or {})},
        "plots": [{"plot": list(GENESIS_PLOT), "endpoint": endpoint}],
    }
    Genesis.parse(doc)
    return doc


@dataclass
class PlotEntry:
    status: str  # "live" | "ruin"
    holder: str  # live: the holder; ruin: the former holder
    endpoint: str | None  # None for ruins
    offer: tuple[str, int, str | None] | None  # (to, until, snapshot hash)
    grace_until: int | None  # ruin: the former holder may restore while time < grace_until
    snapshot: str | None  # the snapshot the plot keeps (ruin: lapse evidence or release record; live: inherited)
    tenure_since: int  # when the plot became live from free or ruin (claim, restore)
    tenure_reset: int  # max(tenure_since, last unsuspend of the plot or of its holder)
    lapsed: bool = False  # a ruin made by the lapse rule (not released): suspension freezes and extends its grace

    def dump(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "holder": self.holder,
            "endpoint": self.endpoint,
            "offer": list(self.offer) if self.offer else None,
            "grace_until": self.grace_until,
            "snapshot": self.snapshot,
            "tenure_since": self.tenure_since,
            "tenure_reset": self.tenure_reset,
            "lapsed": self.lapsed,
        }


Effect = Callable[[], None]


def evidence_problem(evidence: dict[str, Any], tenure_reset: int, now: int, params: dict[str, int]) -> str | None:
    """Why lapse evidence does not show that a plot went unserved for the whole lapse window (None if it does)."""
    probe_s, lapse_s = params["probe_s"], params["lapse_s"]
    codes, first, last, count = evidence["codes"], evidence["first"], evidence["last"], evidence["count"]
    if any(code not in FAILURE_CODES for code in codes) or sum(codes.values()) != count:
        return "codes must be failure codes that add up to count"
    if count < 1 or first > last:
        return "evidence needs at least one probe, first <= last"
    if first < tenure_reset:
        return "evidence starts before the plot's tenure (or its last unsuspension)"
    if first > now - lapse_s:
        return "evidence does not cover the lapse window"
    if not now - 2 * probe_s <= last <= now:
        return "the last failed probe is not recent"
    if evidence["max_gap"] > 2 * probe_s:
        return "probes are too far apart"
    if count < -(-(last - first) // (2 * probe_s)):  # ceil, in exact integers (every replica gets the same answer)
        return "too few probes for the window"
    return None


class RegistryState:
    """The registry state at some height of the log (deterministic; see the module docstring)."""

    def __init__(self, genesis: Genesis) -> None:
        self.genesis = genesis
        self.world = genesis.world
        self.params = genesis.params
        self.steward = genesis.steward
        self.prober = genesis.prober
        self.height = 0
        self.time = genesis.time
        self.plots: dict[Plot, PlotEntry] = {
            plot: PlotEntry("live", genesis.steward, endpoint, None, None, None, genesis.time, genesis.time)
            for plot, endpoint in genesis.plots
        }
        self.seq: dict[str, int] = {}
        self.recent: dict[str, list[int]] = {}  # signer -> times of its accepted records in the last hour
        self.recent_claims: list[int] = []  # times of the accepted claims in the last hour (everyone's)
        self.suspended_plots: dict[Plot, str] = {}
        self.suspended_keys: dict[str, str] = {}
        self.agents: dict[str, tuple[str, int]] = {}  # agent key -> (operator, expires)
        self.docs: dict[str, tuple[int, str]] = {}  # doc name -> (version, hash)

    @classmethod
    def initial(cls, genesis: Genesis | dict[str, Any]) -> RegistryState:
        return cls(Genesis.parse(genesis))

    @classmethod
    def replay(cls, genesis: Genesis | dict[str, Any], entries: Iterable[dict[str, Any]]) -> RegistryState:
        """The state after the log entries `{height, time, record}` (raises if the log breaks a rule) [X-9]."""
        state = cls.initial(genesis)
        for entry in entries:
            state.apply(entry["record"], entry["height"], entry["time"])
        return state

    # ---- checks and transitions -----------------------------------------------------------------
    def check(self, record: Any, time: int) -> None:
        """Raise Rejected if `record` would not be accepted at `time`; never changes the state."""
        self._verify(record, time)

    def apply(self, record: Any, height: int, time: int) -> None:
        """Check `record` at `time`, then apply it as the entry at `height` [X-10]."""
        if height != self.height + 1:
            raise ValueError(f"log entry at height {height}, expected {self.height + 1}")
        if not isinstance(time, int) or isinstance(time, bool) or time < self.time:
            raise ValueError(f"log time {time!r} goes back before {self.time}")
        effect = self._verify(record, time)
        effect()
        signer = record["signer"]
        self.seq[signer] = record["seq"]
        if signer not in (self.steward, self.prober):
            self.recent[signer] = [t for t in self.recent.get(signer, ()) if t > time - HOUR] + [time]
        if record["type"] == "claim":
            self.recent_claims = [t for t in self.recent_claims if t > time - HOUR] + [time]
        self.height, self.time = height, time

    def _verify(self, record: Any, now: int) -> Effect:
        records.validate(record, self.genesis)
        if record["world"] != self.world:
            raise Rejected("wrong_world", f"this registry is world {self.world}")
        signer = record["signer"]
        if not canon.check_signed(signer, "record", record):
            raise Rejected("bad_signature", "the signature does not verify")
        if self.is_suspended_key(signer, now):
            raise Rejected("suspended", "the signer (or the operator of this agent) is suspended")
        if record["seq"] <= self.seq.get(signer, 0):
            raise Rejected("stale_seq", f"seq must be greater than {self.seq.get(signer, 0)}")
        if signer not in (self.steward, self.prober):
            if sum(t > now - HOUR for t in self.recent.get(signer, ())) >= self.params["records_per_hour"]:
                raise Rejected("rate_limited", f"at most {self.params['records_per_hour']} records per hour")
        if record["type"] == "claim":
            if sum(t > now - HOUR for t in self.recent_claims) >= self.params["claims_per_hour"]:
                raise Rejected("rate_limited", f"at most {self.params['claims_per_hour']} claims per hour")
        return getattr(self, f"_rule_{record['type']}")(record, signer, now)

    def _held(self, record: dict[str, Any], signer: str, now: int) -> tuple[Plot, PlotEntry]:
        """The live plot of a holder-only record (not_entitled for anyone but its holder)."""
        plot = as_plot(record["plot"])
        entry = self.plots.get(plot)
        if entry is None:
            raise Rejected("invalid", "the plot is free")
        if entry.holder != signer:
            raise Rejected("not_entitled", "only the holder may do this")
        if entry.status != "live":
            raise Rejected("invalid", "the plot is a ruin")
        return plot, entry

    def _rule_claim(self, record: dict[str, Any], signer: str, now: int) -> Effect:
        plot = as_plot(record["plot"])
        if plot in self.suspended_plots:
            raise Rejected("invalid", "the plot is suspended")
        status = self.status(plot, now)
        if status == "free":
            if not any(n in self.plots for n in neighbours(plot)):
                raise Rejected("invalid", "a free plot can be claimed only next to a plot that is not free")
        elif status != "ruin_open":
            raise Rejected("invalid", f"the plot is {status}")
        inherited = self.plots[plot].snapshot if plot in self.plots else None

        def effect() -> None:
            self.plots[plot] = PlotEntry("live", signer, record["endpoint"], None, None, inherited, now, now)

        return effect

    def _rule_update(self, record: dict[str, Any], signer: str, now: int) -> Effect:
        _, entry = self._held(record, signer, now)

        def effect() -> None:
            entry.endpoint = record["endpoint"]  # does not touch the tenure

        return effect

    def _rule_transfer(self, record: dict[str, Any], signer: str, now: int) -> Effect:
        _, entry = self._held(record, signer, now)
        if record["to"] == signer:
            raise Rejected("invalid", "a transfer must offer the plot to another key")

        def effect() -> None:
            entry.offer = (record["to"], now + self.params["offer_s"], record["snapshot"])

        return effect

    def _rule_cancel(self, record: dict[str, Any], signer: str, now: int) -> Effect:
        _, entry = self._held(record, signer, now)
        if entry.offer is None or now > entry.offer[1]:
            raise Rejected("invalid", "there is no pending offer")

        def effect() -> None:
            entry.offer = None

        return effect

    def _rule_accept(self, record: dict[str, Any], signer: str, now: int) -> Effect:
        plot = as_plot(record["plot"])
        entry = self.plots.get(plot)
        if entry is None or entry.offer is None or entry.offer[0] != signer:
            raise Rejected("not_entitled", "the plot is not offered to this key")
        if entry.status != "live" or now > entry.offer[1]:
            raise Rejected("invalid", "the offer has expired")
        offered = entry.offer[2]

        def effect() -> None:
            entry.holder, entry.endpoint, entry.snapshot, entry.offer = signer, record["endpoint"], offered, None

        return effect

    def _rule_release(self, record: dict[str, Any], signer: str, now: int) -> Effect:
        _, entry = self._held(record, signer, now)

        def effect() -> None:
            entry.status, entry.endpoint, entry.offer = "ruin", None, None
            entry.grace_until, entry.snapshot = now, record["snapshot"]  # an open ruin at once
            entry.lapsed = False

        return effect

    def _rule_restore(self, record: dict[str, Any], signer: str, now: int) -> Effect:
        plot = as_plot(record["plot"])
        entry = self.plots.get(plot)
        if entry is None or entry.status != "ruin":
            raise Rejected("invalid", "only a ruin can be restored")
        if entry.holder != signer:
            raise Rejected("not_entitled", "only the former holder may restore a ruin")
        if self.status(plot, now) != "ruin_grace":
            raise Rejected("invalid", "the grace period is over")

        def effect() -> None:
            entry.status, entry.endpoint, entry.offer, entry.grace_until = "live", record["endpoint"], None, None
            entry.lapsed = False
            entry.tenure_since = entry.tenure_reset = now

        return effect

    def _rule_lapse(self, record: dict[str, Any], signer: str, now: int) -> Effect:
        if signer != self.prober:
            raise Rejected("not_entitled", "only the genesis prober signs lapses")
        plot = as_plot(record["plot"])
        entry = self.plots.get(plot)
        if entry is None or entry.status != "live":
            raise Rejected("invalid", "only a live plot can lapse")
        if plot in self.suspended_plots or self.is_suspended_key(entry.holder, now):
            raise Rejected("invalid", "suspension freezes the lapse clock")
        problem = evidence_problem(record["evidence"], entry.tenure_reset, now, self.params)
        if problem:
            raise Rejected("invalid", f"lapse evidence: {problem}")
        kept = record["evidence"]["snapshot"]

        def effect() -> None:
            entry.status, entry.endpoint, entry.offer = "ruin", None, None
            entry.grace_until, entry.snapshot, entry.lapsed = now + self.params["grace_s"], kept, True

        return effect

    def _target(self, record: dict[str, Any], signer: str) -> tuple[str, Any]:
        if signer != self.steward:
            raise Rejected("not_entitled", "only the steward suspends and unsuspends")
        target = record["target"]
        return ("plot", as_plot(target["plot"])) if "plot" in target else ("key", target["key"])

    def _rule_suspend(self, record: dict[str, Any], signer: str, now: int) -> Effect:
        kind, target = self._target(record, signer)
        reason = record["reason"]
        if kind == "plot":
            if target not in self.plots:
                raise Rejected("invalid", "a free plot cannot be suspended")
            if target in self.suspended_plots:
                raise Rejected("invalid", "the plot is already suspended")
            return lambda: self.suspended_plots.__setitem__(target, reason)
        if target in (self.steward, self.prober):
            raise Rejected("invalid", "the steward and the prober cannot be suspended")
        if target in self.suspended_keys:
            raise Rejected("invalid", "the key is already suspended")
        return lambda: self.suspended_keys.__setitem__(target, reason)

    def _rule_unsuspend(self, record: dict[str, Any], signer: str, now: int) -> Effect:
        kind, target = self._target(record, signer)
        table: dict[Any, str] = self.suspended_plots if kind == "plot" else self.suspended_keys
        if target not in table:
            raise Rejected("invalid", "the target is not suspended")

        def effect() -> None:
            del table[target]
            if kind == "plot":
                self.plots[target].tenure_reset = now  # the lapse window starts again
                return
            # the key's plots, and those of the agents it certified: the frozen clocks start again
            frozen = {target} | {a for a, (op, expires) in self.agents.items() if op == target and now < expires}
            for entry in self.plots.values():
                if entry.holder not in frozen:
                    continue
                if entry.status == "live":
                    entry.tenure_reset = now
                elif entry.lapsed:  # a released ruin was given up: it gets no new grace
                    entry.grace_until = max(entry.grace_until or now, now + self.params["grace_s"])

        return effect

    def _rule_publish(self, record: dict[str, Any], signer: str, now: int) -> Effect:
        if signer != self.steward:
            raise Rejected("not_entitled", "only the steward publishes documents")
        doc, version = record["doc"], record["version"]
        current = self.docs.get(doc, (0, ""))[0]
        if version <= current:
            raise Rejected("invalid", f"{doc} version must be greater than {current}")
        return lambda: self.docs.__setitem__(doc, (version, record["hash"]))

    def _rule_certify(self, record: dict[str, Any], signer: str, now: int) -> Effect:
        """The agent consents (its signature over the certificate), so no key can make another its agent unasked.
        While a certificate holds, only its operator renews it; once it has expired the agent is bound to nobody
        (operator sanctions no longer reach it either) and another operator may certify it."""
        agent, expires = record["agent"], record["expires"]
        if agent in (signer, self.steward, self.prober):
            raise Rejected("invalid", "an operator cannot certify itself, the steward or the prober")
        cert = {"agent": agent, "operator": signer, "issued": record["issued"], "expires": expires}
        if not canon.check(agent, "cert", cert, record["consent"]):
            raise Rejected("not_entitled", "the agent did not consent (its signature over the certificate)")
        operator = self.agent_operator(agent, now)
        if operator is not None and operator != signer:
            raise Rejected("not_entitled", "the agent is certified by another operator")
        if expires <= now:
            raise Rejected("invalid", "the certificate has expired")
        return lambda: self.agents.__setitem__(agent, (signer, expires))

    # ---- queries ---------------------------------------------------------------------------------
    def status(self, plot: Plot, now: int) -> str:
        """free | live | ruin_grace | ruin_open (a ruin whose former holder is suspended stays in grace)."""
        entry = self.plots.get(as_plot(plot))
        if entry is None:
            return "free"
        if entry.status == "live":
            return "live"
        if entry.lapsed and self.is_suspended_key(entry.holder, now):
            return "ruin_grace"  # a lapsed plot's grace is frozen while its former holder is suspended
        if entry.grace_until is not None and now < entry.grace_until:
            return "ruin_grace"
        return "ruin_open"

    def is_suspended_key(self, key: str, now: int) -> bool:
        """The key is suspended, or it is a certified agent (unexpired) whose operator is suspended [X-7]."""
        if key in self.suspended_keys:
            return True
        agent = self.agents.get(key)
        return agent is not None and now < agent[1] and agent[0] in self.suspended_keys

    def view(self, plot: Plot, now: int) -> dict[str, Any] | None:
        """The public view of a plot that is not free."""
        plot = as_plot(plot)
        entry = self.plots.get(plot)
        if entry is None:
            return None
        offer = entry.offer
        return {
            "plot": list(plot),
            "status": self.status(plot, now),
            "holder": entry.holder,
            "endpoint": entry.endpoint,
            "offer": {"to": offer[0], "until": offer[1]} if offer and now <= offer[1] else None,
            "grace_until": entry.grace_until if entry.status == "ruin" else None,
            "snapshot": entry.snapshot,
            "suspended": self.suspended_plots.get(plot),
        }

    def holdings(self, key: str) -> list[Plot]:
        """The live plots `key` holds."""
        return sorted(p for p, e in self.plots.items() if e.status == "live" and e.holder == key)

    def offers_to(self, key: str, now: int) -> list[Plot]:
        """The live plots with a pending (unexpired) offer to `key`."""
        return sorted(
            p
            for p, e in self.plots.items()
            if e.status == "live" and e.offer is not None and e.offer[0] == key and now <= e.offer[1]
        )

    def agent_operator(self, key: str, now: int) -> str | None:
        """The operator that certified `key` as its agent, while the certification holds."""
        agent = self.agents.get(key)
        return agent[0] if agent is not None and now < agent[1] else None

    def dump(self) -> dict[str, Any]:
        """The whole state as plain JSON (equal dumps = equal states)."""
        return {
            "world": self.world,
            "height": self.height,
            "time": self.time,
            "plots": {plot_key(p): self.plots[p].dump() for p in sorted(self.plots)},
            "seq": dict(sorted(self.seq.items())),
            "recent": {k: list(v) for k, v in sorted(self.recent.items())},
            "recent_claims": list(self.recent_claims),
            "suspended_plots": {plot_key(p): r for p, r in sorted(self.suspended_plots.items())},
            "suspended_keys": dict(sorted(self.suspended_keys.items())),
            "agents": {k: list(v) for k, v in sorted(self.agents.items())},
            "docs": {k: list(v) for k, v in sorted(self.docs.items())},
        }
