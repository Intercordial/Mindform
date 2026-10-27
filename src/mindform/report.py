"""The composition report ([S-8]): a mind's functor catalog and its current composition as deterministic data.

Two levels: the catalog (functors with their types `requires -> provides`,
plus the kernel's static type) and the composition (instances in start order
with their full signatures, the resolved bindings and the design in effect). The
same configuration and stored versions give byte-identical output: everything is
sorted, nothing carries a timestamp or an id. `mindform modules <mind>
[--json]` prints it for a mind that is not running; the house serves it live
at `/modules.json`.
"""

from __future__ import annotations

import json
from typing import Any

from mindform.catalog import Catalog, Functor, Services
from mindform.env.base import Env
from mindform.env.compose import Composite
from mindform.kernel import KERNEL_FUNCTOR
from mindform.module import Module
from mindform.ontology import MindHome
from mindform.xirang.deps import XirangDeps

SERVICE_NAMES = ("frontends", "heartbeat", "relay", "xirang")


def report(
    catalog: Catalog,
    composite: Composite,
    *,
    definition: dict[str, Any],
    services: Services | None = None,
    plan: dict[str, str] | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """The report of one composition. `plan` maps the planned instance names to functor ids; a planned instance
    that is not a member is reported as absent (its functor yielded nothing in this run, e.g. the xirang, voice
    and vision environments without a Xirang deployment). An instance that is not in the plan is attributed to the
    functor whose result class it is an instance of (the kernel included), else to its class alone."""
    members = {m.name for m in composite.modules}
    functors = [catalog.get(fid) for fid in catalog.ids()]
    if "kernel" not in catalog:
        functors.append(KERNEL_FUNCTOR)  # built by the mind, not the catalog; its static type is still a type
    out: dict[str, Any] = {
        "catalog": [_functor_dict(f) for f in sorted(functors, key=lambda f: f.id)],
        "composition": {
            "instances": [_instance_dict(catalog, m, plan or {}) for m in composite.modules],
            "bindings": [
                {"instance": inst, "interface": iface, "to": _target(provider)}
                for (inst, iface), provider in sorted(composite.bindings.items())
            ],
            "order": [m.name for m in composite.modules],
            "absent": sorted(n for n in (plan or {}) if n not in members),
            "services": service_names(services),
        },
        "definition": definition,
    }
    if name is not None:
        out["mind"] = name
    return out


def to_json(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def service_names(services: Services | None) -> list[str]:
    """The external services present in a functor's arguments: constants outside the composition."""
    if services is None:
        return []
    present = {  # by attribute, so a Services with more or fewer fields still reports what it has
        "frontends": bool(getattr(services, "frontends", None)),
        "heartbeat": getattr(services, "heartbeat_seconds", None) is not None,
        "relay": bool(getattr(services, "relay_url", None)),
        "xirang": getattr(services, "xirang", None) is not None,
    }
    return [n for n in SERVICE_NAMES if present.get(n)]


def _functor_dict(f: Functor) -> dict[str, Any]:
    requires, provides = f.type()
    return {
        "id": f.id,
        "kind": f.kind,
        "cls": _cls_name(f.cls),
        "requires": [r.to_dict() for r in requires],
        "provides": [i.to_dict() for i in provides],
        "config": sorted(f.config),
    }


def _instance_dict(catalog: Catalog, m: Module, plan: dict[str, str]) -> dict[str, Any]:
    d = m.signature().to_dict()
    d["functor"] = functor_id(catalog, m, plan)
    d["cls"] = _cls_name(type(m))
    if isinstance(m, Env) and (segments := m.segments()):  # context segments it offers ([O-9])
        d["segments"] = [
            {"name": s.name, "tier": str(s.tier), "description": s.description}
            for s in sorted(segments, key=lambda s: s.name)
        ]
    return d


def functor_id(catalog: Catalog, m: Module, plan: dict[str, str] | None = None) -> str | None:
    """The functor an instance was built by: from the plan, else the functor whose result class is the instance's
    exact class (the first by id; the kernel's static type counts), else None."""
    fid = (plan or {}).get(m.name)
    if fid is not None and fid in catalog:
        return fid
    for fid in catalog.ids():
        if catalog.get(fid).cls is type(m):
            return fid
    return KERNEL_FUNCTOR.id if type(m) is KERNEL_FUNCTOR.cls else None


def _target(provider: Any) -> str | list[str] | None:
    if provider is None:
        return None
    if isinstance(provider, list):
        return [p.name for p in provider]
    return provider.name


def _cls_name(t: type) -> str:
    return f"{t.__module__}.{t.__qualname__}"


# ---- minds ---------------------------------------------------------------------------------------
def report_mind(mind: Any) -> dict[str, Any]:
    """The report of a mind, running or not: the composition it holds at this moment, its catalog, services and
    genome, and its plan (what is absent)."""
    return report(
        mind.catalog, mind.composition, definition=definition_of(mind), services=mind.services, plan=mind.plan(),
        name=mind.name,
    )  # fmt: skip


def definition_of(mind: Any) -> dict[str, Any]:
    """The stage in effect (version, reason, canonical program), the version pending, and the tunable values the
    program sets (`instance.parameter`): deterministic for the same configuration and stored versions."""
    d = mind.designer
    applied = d.applied.definition
    space = d.space()
    tunables = {
        f"{name}.{key}": value
        for name, m in sorted(applied.checked.run.members.items())
        for key, value in sorted(m.args.items())
        if key in space.tunable(m.functor) and key != "policy"
    }
    pending = d.pending
    return {
        "version": applied.version,
        "reason": applied.reason,
        "source": applied.source,
        "pending": pending.version if pending is not None else None,
        "tunables": tunables,
        "codec": "meta",
    }


def plan_mind(home: MindHome, *, profile: str | None = None, xirang: XirangDeps | None = None) -> dict[str, Any]:
    """The report of a mind's home: built the way `mindform run` / `mindform up` build it (configuration + current
    genome, the catalog applied), nothing started. With a Xirang deployment (`xirang_standin()` will do) the
    xirang, voice and vision environments are members, as under `mindform up`; without one they are absent, as
    under `mindform run`."""
    from mindform.assembly import build_mind

    return report_mind(build_mind(home, profile=profile, xirang=xirang, read_only=True))


class _StandinWindow:
    """Stands in for the owner's window (the Gateway) in a plan: the functors only keep a reference to it."""

    owner_name = "owner"
    watching = False

    def __init__(self) -> None:
        self.voices: dict[str, Any] = {}
        self.eyes: dict[str, Any] = {}
        self.watchers: dict[str, Any] = {}

    def attach_mind(self, name: str, env: Any) -> None: ...

    def detach_mind(self, name: str) -> None: ...

    async def speak_audio(self, agent: str, text: str, tone: str | None) -> tuple[str, int] | None:
        return None


def xirang_standin() -> XirangDeps:
    """A stand-in for the house's Xirang deployment, for a plan that is only reported (`mindform modules`): the
    functors are inert, so nothing connects, and the members' signatures do not depend on these values."""
    return XirangDeps(registry_url="ws://127.0.0.1:8772/registry", world="standin", owner_key="", owner_name="owner",
                      gateway=_StandinWindow())  # fmt: skip


# ---- text form -----------------------------------------------------------------------------------
def render_text(data: dict[str, Any]) -> str:
    """A readable table of the composition: instances in start order, kind, functor, requirements -> providers."""
    comp = data["composition"]
    bound: dict[tuple[str, str], Any] = {(b["instance"], b["interface"]): b["to"] for b in comp["bindings"]}
    rows: list[tuple[str, str, str, str]] = []
    for inst in comp["instances"]:
        reqs = []
        for r in inst["requires"]:
            to = bound.get((inst["name"], r["name"]))
            shown = "(none)" if to is None else ", ".join(to) if isinstance(to, list) else to
            reqs.append(f"{_mark(r)} -> {shown}")
        rows.append((inst["name"], inst["kind"], inst.get("functor") or inst["cls"], "; ".join(reqs) or "-"))
    d = data["definition"]
    pending = f" (v{d['pending']} pending)" if d.get("pending") else ""
    lines = [f"mind: {data.get('mind', '?')}  design v{d['version']}{pending}  codec {d['codec']}"]
    lines.append(f"services: {', '.join(comp['services']) or 'none'}")
    if comp["absent"]:
        lines.append(f"absent (planned, not built in this run): {', '.join(comp['absent'])}")
    lines.append("")
    header = ("instance", "kind", "functor", "requires -> bound to")
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(3)]
    lines.append("  ".join(h.ljust(w) for h, w in zip(header, widths, strict=False)) + "  " + header[3])
    for r in rows:
        lines.append("  ".join(c.ljust(w) for c, w in zip(r, widths, strict=False)) + "  " + r[3])
    lines.append("")
    lines.append(f"catalog ({len(data['catalog'])} functors):")
    for f in data["catalog"]:
        req = ", ".join(_mark(r) for r in f["requires"])
        prov = ", ".join(i["name"] for i in f["provides"])
        lines.append(f"  {f['id']:<12} {f['kind']:<10} ({req}) -> ({prov})")
    return "\n".join(lines) + "\n"


def _mark(r: dict[str, Any]) -> str:
    return f"{r['name']}{'*' if r['many'] else '?' if r['optional'] else ''}"
