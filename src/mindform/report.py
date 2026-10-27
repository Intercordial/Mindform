"""The composition report ([S-8], schema 2 [S-14]): catalog, packages and every mind's composition as data.

Schema 2 (design M11 §1.1):

    {
      "schema": 2,
      "catalog":  [{id, kind, cls, requires, provides, config, origin, package?}],   -- every functor's type
      "packages": [{id, version, kind, entry, description, author, licence, capabilities, allowed, origin,
                    host, ok, reason}],                                               -- the load reports
      "services": ["frontends", "relay", "xirang", ...],                             -- constants outside minds
      "minds": {
        "<name>": {
          "composition": {instances, bindings, order, absent, services},             -- as in schema 1
          "plan":   {"instances": {name: functor id}, "binds": {"inst.iface": provider}},
          "definition":  {version, reason, source, pending, tunables, codec},        -- the stage in effect
          "definitions": [{version, reason, plan: {instances, binds} | null, error: null | str}]
        }
      }
    }

`plan` is the static plan a wake boundary composes (`Mind.static_plan`: the kernel included) with the
definition's explicit binds; `definitions` is the same for every stored version of the mind's definition
(version 0 is the operator's design), each evaluated to its plan under this run's configuration (R2's
`Designer.stage`), nothing instantiated. A binding key is `<instance>.<interface>`: instance names contain no
dots, so the split is at the first one (interfaces like `kernel.events` do). Schema 1 is the per-mind report
(`report_mind`: catalog, composition, definition, mind), still produced for one mind. Everything is sorted and
nothing carries a timestamp or an id: the same configuration and stored versions give byte-identical output.

The golden set (`golden_cases`, `testdata/modules_golden.json`) pins the static resolution of plans for the
tool's client-side engine: each case is a catalog of functor types, a plan `{instances, binds}` and what
`Composite.check` / `Composite.resolve_plan` say, an error classified into one of `ERROR_KINDS`:

    name       an instance name that is not a name (`check_name`)
    reserved   a kernel member's name taken by a member of another kind
    missing    a requirement no member provides (a member is never its own provider)
    ambiguous  a requirement several members provide, with no explicit bind
    version    a provider of the required interface at another version (also through an explicit bind)
    bind       an explicit bind naming an instance or interface that is not there, or a provider that does not
               provide it
    cycle      a dependency cycle

Resolution order matters for which error is reported first: explicit binds are validated first (sorted by
instance, then interface), then instances in name order, each one's requirements in declaration order.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from mindform.catalog import Catalog, Functor, Services
from mindform.definition.designer import STAGE_ERRORS
from mindform.env.base import Env
from mindform.env.compose import Binds, Composite, CompositionError
from mindform.kernel import KERNEL_FUNCTOR
from mindform.module import Interface, Module, Requirement
from mindform.ontology import MindHome
from mindform.packages import SERVICE_NAMES, LoadReport
from mindform.paths import REPO_ROOT
from mindform.xirang.deps import XirangDeps

__all__ = [
    "ERROR_KINDS",
    "SCHEMA",
    "SERVICE_NAMES",
    "check_plan",
    "definition_history",
    "definition_of",
    "error_kind",
    "golden_cases",
    "modules_page",
    "modules_placeholder",
    "plan_mind",
    "plan_minds",
    "render_text",
    "report",
    "report_house",
    "report_mind",
    "report_v2",
    "service_names",
    "to_json",
    "xirang_standin",
]

SCHEMA = 2
ERROR_KINDS = ("name", "reserved", "missing", "ambiguous", "version", "bind", "cycle")


def report(
    catalog: Catalog,
    composite: Composite,
    *,
    definition: dict[str, Any],
    services: Services | None = None,
    plan: dict[str, str] | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """The schema 1 report of one composition. `definition` is the design in effect (`definition_of`). `plan`
    maps the planned instance names to functor ids; a planned instance that is not a member is reported as absent
    (its functor yielded nothing in this run, e.g. the xirang, voice and vision environments without a Xirang
    deployment). An instance that is not in the plan is attributed to the functor whose result class it is an
    instance of (the kernel included), else to its class alone."""
    out: dict[str, Any] = {
        "catalog": catalog_dicts(catalog),
        "composition": composition_dict(catalog, composite, services=services, plan=plan),
        "definition": definition,
    }
    if name is not None:
        out["mind"] = name
    return out


def catalog_dicts(catalog: Catalog) -> list[dict[str, Any]]:
    functors = catalog.functors()
    if "kernel" not in catalog:
        functors.append(KERNEL_FUNCTOR)  # built by the mind, not the catalog; its static type is still a type
    return [_functor_dict(f) for f in sorted(functors, key=lambda f: f.id)]


def composition_dict(
    catalog: Catalog, composite: Composite, *, services: Services | None = None, plan: dict[str, str] | None = None
) -> dict[str, Any]:
    members = {m.name for m in composite.modules}
    return {
        "instances": [_instance_dict(catalog, m, plan or {}) for m in composite.modules],
        "bindings": [
            {"instance": inst, "interface": iface, "to": _target(provider)}
            for (inst, iface), provider in sorted(composite.bindings.items())
        ],
        "order": [m.name for m in composite.modules],
        "absent": sorted(n for n in (plan or {}) if n not in members),
        "services": service_names(services),
    }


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
    out = {
        "id": f.id,
        "kind": f.kind,
        "cls": _cls_name(f.cls),
        "requires": [r.to_dict() for r in requires],
        "provides": [i.to_dict() for i in provides],
        "config": sorted(f.config),
        "origin": f.origin,
    }
    if f.manifest is not None:
        out["package"] = f.manifest.get("id", f.id)
    return out


def _package_dict(r: LoadReport) -> dict[str, Any]:
    m = r.manifest or {}
    return {
        "id": r.id,
        "version": m.get("version"),
        "kind": m.get("kind"),
        "entry": m.get("entry"),
        "description": m.get("description"),
        "author": m.get("author"),
        "licence": m.get("licence"),
        "capabilities": list(m.get("capabilities", [])),
        "allowed": list(m.get("allowed", [])),
        "origin": r.origin,
        "host": dict(m.get("host") or {"out_of_process": False}),
        "ok": r.ok,
        "reason": r.reason,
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


# ---- plans ----------------------------------------------------------------------------------------
def plan_dict(plan: Mapping[str, Functor], binds: Binds | None = None) -> dict[str, Any]:
    """A typed plan as data: `{instances: {name: functor id}, binds: {"inst.iface": provider}}`."""
    return {
        "instances": {name: f.id for name, f in sorted(plan.items())},
        "binds": {f"{inst}.{iface}": p for (inst, iface), p in sorted((binds or {}).items())},
    }


def error_kind(exc: Exception) -> str:
    """The class of a static check's refusal (`ERROR_KINDS`), from the exception `Composite.check` raised."""
    msg = str(exc)
    if not isinstance(exc, CompositionError):
        return "name"  # ValueError from check_name
    if "is reserved for the mind's" in msg:
        return "reserved"
    if msg.startswith("bind "):
        return "bind"
    if "offers version" in msg:
        return "version"
    if "provided by several" in msg:
        return "ambiguous"
    if "which no module provides" in msg:
        return "missing"
    if "dependency cycle" in msg:
        return "cycle"
    raise ValueError(f"unclassified composition error: {msg}")  # pragma: no cover - every message is classified


def check_plan(plan: Mapping[str, Functor], binds: Binds | None = None) -> dict[str, Any]:
    """What the static check says of a plan: `{ok: true, order, bindings}` (bindings keyed `inst.iface`: a provider
    name, the sorted names of a `many` requirement's providers, or null for an absent optional one), or
    `{ok: false, error_kind, message}`."""
    try:
        order = Composite.check(dict(plan), binds)
        bindings = Composite.resolve_plan(dict(plan), binds)
    except ValueError as exc:  # CompositionError, or check_name's ValueError
        return {"ok": False, "error_kind": error_kind(exc), "message": str(exc)}
    return {"ok": True, "order": order, "bindings": {f"{i}.{n}": p for (i, n), p in sorted(bindings.items())}}


# ---- minds ---------------------------------------------------------------------------------------
def report_mind(mind: Any) -> dict[str, Any]:
    """The schema 1 report of a mind, running or not: the composition it holds at this moment, its catalog,
    services and the design in effect, and its plan (what is absent)."""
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


def mind_dict(mind: Any) -> dict[str, Any]:
    """A mind's entry in a schema 2 report: composition, plan, the design in effect and the static plans of every
    stored version of its definition."""
    return {
        "composition": composition_dict(mind.catalog, mind.composition, services=mind.services, plan=mind.plan()),
        "plan": plan_dict(mind.static_plan(), mind.binds),
        "definition": definition_of(mind),
        "definitions": definition_history(mind),
    }


def definition_history(mind: Any) -> list[dict[str, Any]]:
    """The static plan of every stored version of the mind's definition (version 0: the operator's design), the
    current one included, each evaluated under this run's configuration without instantiating anything; a
    version that no longer evaluates (a functor withdrawn, a package unloaded, a bound violated) carries `error`
    and no plan."""
    d = mind.designer
    out: list[dict[str, Any]] = []
    for v in [0, *d.store.versions()]:
        entry: dict[str, Any] = {"version": v, "reason": "", "plan": None, "error": None}
        try:
            entry["reason"] = str(d.store.meta(v).get("reason", ""))
            staged = d.stage(v)
            entry["plan"] = plan_dict(mind.static_plan(staged), staged.binds)
        except STAGE_ERRORS as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
        out.append(entry)
    return out


def report_v2(catalog: Catalog, minds: Mapping[str, Any], *, services: Services | None = None) -> dict[str, Any]:
    """The schema 2 report: the catalog (with origins), the packages' load reports, the house services and every
    mind (`mind_dict`). `services` default to the first mind's. A mind given as a dict is taken as its entry
    (e.g. `{"error": why}` for one whose report failed)."""
    first = next((m for m in minds.values() if not isinstance(m, dict)), None)
    return {
        "schema": SCHEMA,
        "catalog": catalog_dicts(catalog),
        "packages": [_package_dict(r) for r in catalog.reports],
        "services": service_names(services if services is not None else getattr(first, "services", None)),
        "minds": {name: m if isinstance(m, dict) else mind_dict(m) for name, m in sorted(minds.items())},
    }


def report_house(catalog: Catalog, minds: Mapping[str, Any], *, services: Services | None = None) -> dict[str, Any]:
    """`report_v2` of running minds, one mind's failure (its plan does not evaluate under a config edit) reported
    in its place as `{"error": why}` rather than hiding the others."""
    entries: dict[str, Any] = {}
    for name, mind in minds.items():
        if services is None:
            services = getattr(mind, "services", None)
        try:
            entries[name] = mind_dict(mind)
        except Exception as exc:  # noqa: BLE001 - one mind's trouble must not hide the others
            entries[name] = {"error": f"{type(exc).__name__}: {exc}"}
    return report_v2(catalog, entries, services=services)


def plan_mind(
    home: MindHome, *, profile: str | None = None, xirang: XirangDeps | None = None, catalog: Catalog | None = None
) -> dict[str, Any]:
    """The schema 1 report of a mind's home: built the way `mindform run` / `mindform up` build it (configuration
    + current definition, the catalog applied), nothing started or written. With a Xirang deployment
    (`xirang_standin()` will do) the xirang, voice and vision environments are members, as under `mindform up`;
    without one they are absent, as under `mindform run`."""
    from mindform.assembly import build_mind

    return report_mind(build_mind(home, profile=profile, xirang=xirang, catalog=catalog, read_only=True))


def plan_minds(
    homes: list[MindHome],
    *,
    profile: str | None = None,
    xirang: XirangDeps | None = None,
    catalog: Catalog | None = None,
) -> dict[str, Any]:
    """The schema 2 report of several minds' homes, built like `plan_mind` from one catalog (default: the house's,
    `assembly.catalog()`). A mind that does not build (its configuration names an unknown functor, a plan that
    does not compose) is reported in its place as `{"error": why}`, like `report_house` does."""
    from mindform.assembly import build_mind
    from mindform.assembly import catalog as house_catalog

    cat = catalog if catalog is not None else house_catalog()
    entries: dict[str, Any] = {}
    services: Services | None = None
    for h in homes:
        try:
            mind = build_mind(h, profile=profile, xirang=xirang, catalog=cat, read_only=True)
            entries[h.name] = mind_dict(mind)
        except Exception as exc:  # noqa: BLE001 - one mind's trouble must not hide the others
            entries[h.name] = {"error": f"{type(exc).__name__}: {exc}"}
        else:
            services = services if services is not None else mind.services
    return report_v2(cat, entries, services=services)


def modules_page() -> Path | None:
    """The tool's page: the single-file build `web/dist/modules.html` (`cd web && npm run build:modules`), or
    None when it has not been built (the source page is a Vite entry: it does not work served as is)."""
    page = REPO_ROOT / "web" / "dist" / "modules.html"
    return page if page.exists() else None


def modules_placeholder() -> str:
    """What is served at /modules while the tool is not built: how to build it, and where the report is."""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Mindform modules</title></head>'
        '<body style="font-family: system-ui, sans-serif; max-width: 40em; margin: 3em auto; line-height: 1.5">'
        "<h1>The module tool is not built</h1>"
        "<p>This page serves <code>web/dist/modules.html</code>, which does not exist yet. Build it once:</p>"
        "<pre>cd web &amp;&amp; npm install &amp;&amp; npm run build:modules</pre>"
        '<p>The report itself is at <a href="modules.json"><code>/modules.json</code></a> (schema 2).</p>'
        "</body></html>\n"
    )


class _StandinWindow:
    """Stands in for the owner's window (the Gateway) in a plan: the functors only keep a reference to it."""

    owner_name = "owner"
    watching = False

    def __init__(self) -> None:
        self.voices: dict[str, Any] = {}
        self.eyes: dict[str, Any] = {}
        self.watchers: dict[str, Any] = {}
        self.presences: dict[str, Any] = {}
        self.minds: dict[str, Any] = {}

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
    """A readable form of a report (schema 1 or 2): per mind the instances in start order, kind, functor,
    requirements -> providers, and the design history; then the packages and the catalog."""
    if data.get("schema") == SCHEMA:
        lines: list[str] = []
        for name, m in data["minds"].items():
            if "error" in m:
                lines.append(f"mind: {name}  error: {m['error']}\n")
                continue
            lines.append(_mind_text(name, m))
            versions = ", ".join(
                f"v{g['version']}" + (f" ({g['error']})" if g["error"] else "") for g in m["definitions"]
            )
            lines.append(f"design history: {versions}\n")
        if data["packages"]:
            lines.append(f"packages ({len(data['packages'])}):")
            for p in data["packages"]:
                status = "loaded" if p["ok"] else f"refused: {p['reason']}"
                lines.append(
                    f"  {p['id'] or '?':<12} {p['version'] or '-':<8} {p['kind'] or '-':<10} {p['origin']}  {status}"
                )
            lines.append("")
        lines.append(_catalog_text(data["catalog"]))
        return "\n".join(lines)
    return _mind_text(data.get("mind", "?"), data) + "\n" + _catalog_text(data["catalog"])


def _mind_text(name: str, data: dict[str, Any]) -> str:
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
    lines = [f"mind: {name}  design v{d['version']}{pending}  codec {d['codec']}"]
    lines.append(f"services: {', '.join(comp['services']) or 'none'}")
    if comp["absent"]:
        lines.append(f"absent (planned, not built in this run): {', '.join(comp['absent'])}")
    lines.append("")
    header = ("instance", "kind", "functor", "requires -> bound to")
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(3)]
    lines.append("  ".join(h.ljust(w) for h, w in zip(header, widths, strict=False)) + "  " + header[3])
    for r in rows:
        lines.append("  ".join(c.ljust(w) for c, w in zip(r, widths, strict=False)) + "  " + r[3])
    return "\n".join(lines) + "\n"


def _catalog_text(catalog: list[dict[str, Any]]) -> str:
    lines = [f"catalog ({len(catalog)} functors):"]
    for f in catalog:
        req = ", ".join(_mark(r) for r in f["requires"])
        prov = ", ".join(i["name"] for i in f["provides"])
        where = "" if f.get("origin", "builtin") == "builtin" else f"  [{f['origin']}]"
        lines.append(f"  {f['id']:<12} {f['kind']:<10} ({req}) -> ({prov}){where}")
    return "\n".join(lines) + "\n"


def _mark(r: dict[str, Any]) -> str:
    return f"{r['name']}{'*' if r['many'] else '?' if r['optional'] else ''}"


# ---- the golden set ([S-14]) ----------------------------------------------------------------------------
def _type(id: str, kind: str, provides: tuple[Interface, ...] = (), requires: tuple[Requirement, ...] = ()) -> Functor:
    """A functor of a synthetic type (never applied): the golden set is about types, not implementations."""
    cls = type(f"G_{id}", (Module,), {"kind": kind, "provides": tuple(provides), "requires": tuple(requires)})
    cls.__module__ = __name__
    return Functor(id, cls, lambda a: None, kind=kind)


ENV = Interface("env", 1)


def _env(id: str, *requires: Requirement, provides: tuple[Interface, ...] = ()) -> Functor:
    return _type(id, "env", (ENV, *provides), requires)


def golden_cases() -> list[dict[str, Any]]:
    """The cases of `testdata/modules_golden.json`: {name, catalog, plan: {instances, binds}, expected}."""
    ident = Interface("identity", 1)
    ident2 = Interface("identity", 2)
    probe = Interface("probe", 1)
    functors = {
        "kernel": KERNEL_FUNCTOR,
        "plain": _env("plain"),
        "other": _env("other"),
        "identity": _env("identity", provides=(ident,)),
        "identity_v2": _env("identity_v2", provides=(ident2,)),
        "social": _env("social", Requirement("identity", 1)),
        "wants_v2": _env("wants_v2", Requirement("identity", 2)),
        "maybe_social": _env("maybe_social", Requirement("identity", 1, optional=True)),
        "wants_probe": _env("wants_probe", Requirement("probe", 1)),
        "all_identities": _env("all_identities", Requirement("identity", 1, many=True)),
        "probe": _env("probe", provides=(probe,)),
        "mirror": _env("mirror", Requirement("kernel.events", 1, optional=True)),
        "design": _env("design", Requirement("mind", 1)),
        "self_provider": _env("self_provider", Requirement("identity", 1), provides=(ident,)),
        "organizer": _type(
            "organizer",
            "organizer",
            (Interface("organizer", 1),),
            (Requirement("kernel.services", 1), Requirement("env", 1, many=True)),
        ),  # fmt: skip
        "codec": _type("codec", "codec", (Interface("codec", 1),)),
        "llm": _type("llm", "llm", (Interface("llm", 1),)),
        "router": _type("router", "router", (Interface("router", 1),), (Requirement("llm", 1, many=True),)),
        "harness": _type(
            "harness",
            "harness",
            (Interface("harness", 1),),
            (
                Requirement("kernel.services", 1),
                Requirement("organizer", 1),
                Requirement("codec", 1),
                Requirement("router", 1),
                Requirement("env", 1, many=True),
            ),
        ),  # fmt: skip
        "counter": _env("counter", Requirement("env", 1, many=True, optional=True)),
        "ring_a": _env("ring_a", Requirement("ring_b", 1), provides=(Interface("ring_a", 1),)),
        "ring_b": _env("ring_b", Requirement("ring_a", 1), provides=(Interface("ring_b", 1),)),
        "bus_a": _env("bus_a", Requirement("bus_b", 1, many=True), provides=(Interface("bus_a", 1),)),
        "bus_b": _env("bus_b", Requirement("bus_a", 1), provides=(Interface("bus_b", 1),)),
    }
    kernel_members = {"kernel": "kernel", "organizer": "organizer", "codec": "codec", "llm": "llm",
                      "router": "router", "harness": "harness"}  # fmt: skip
    cases: list[tuple[str, dict[str, str], Binds]] = [
        ("kernel_only", {"kernel": "kernel"}, {}),
        ("independent_members_order_by_name", {"plain": "plain", "other": "other", "kernel": "kernel"}, {}),
        ("simple_dependency", {"identity": "identity", "social": "social"}, {}),
        ("shared_provider", {"identity": "identity", "social": "social", "social_b": "social"}, {}),
        ("generative_renamed_instances", {"id_a": "identity", "soc_x": "social"}, {}),
        ("optional_absent", {"maybe_social": "maybe_social"}, {}),
        ("optional_present", {"maybe_social": "maybe_social", "identity": "identity"}, {}),
        ("many_sorted_by_name", {**kernel_members, "zeta": "plain", "alpha": "plain", "mid": "identity"}, {}),
        ("many_empty", {**kernel_members}, {}),
        ("many_with_optional_flag", {"counter": "counter", "plain": "plain"}, {}),
        ("kernel_interfaces", {"kernel": "kernel", "design": "design", "mirror": "mirror"}, {}),
        ("kernel_optional_absent", {"mirror": "mirror"}, {}),
        (
            "explicit_bind_disambiguates",
            {"identity": "identity", "id_b": "identity", "social": "social"},
            {("social", "identity"): "id_b"},
        ),  # fmt: skip
        ("explicit_bind_redundant", {"identity": "identity", "social": "social"}, {("social", "identity"): "identity"}),
        (
            "version_mismatch_ignored_when_another_fits",
            {"identity": "identity", "identity_v2": "identity_v2", "social": "social"},
            {},
        ),  # fmt: skip
        ("missing_requirement", {"social": "social"}, {}),
        ("self_provider_is_not_a_candidate", {"self_provider": "self_provider"}, {}),
        ("ambiguous_providers", {"identity": "identity", "id_b": "identity", "social": "social"}, {}),
        ("wrong_version", {"identity_v2": "identity_v2", "social": "social"}, {}),
        ("wrong_version_other_way", {"identity": "identity", "wants_v2": "wants_v2"}, {}),
        (
            "many_collects_every_provider",
            {"all_identities": "all_identities", "identity": "identity", "id_b": "identity"},
            {},
        ),  # fmt: skip
        (
            "wrong_version_in_many",
            {"all_identities": "all_identities", "identity": "identity", "identity_v2": "identity_v2"},
            {},
        ),  # fmt: skip
        (
            "explicit_bind_wrong_version",
            {"identity": "identity", "identity_v2": "identity_v2", "social": "social"},
            {("social", "identity"): "identity_v2"},
        ),  # fmt: skip
        ("bind_unknown_instance", {"identity": "identity", "social": "social"}, {("nobody", "identity"): "identity"}),
        ("bind_not_required", {"identity": "identity", "plain": "plain"}, {("plain", "identity"): "identity"}),
        ("bind_unknown_provider", {"identity": "identity", "social": "social"}, {("social", "identity"): "id_b"}),
        (
            "bind_provider_lacks_interface",
            {"identity": "identity", "plain": "plain", "social": "social"},
            {("social", "identity"): "plain"},
        ),  # fmt: skip
        ("cycle_of_two", {"ring_a": "ring_a", "ring_b": "ring_b"}, {}),
        ("cycle_through_many", {"bus_a": "bus_a", "bus_b": "bus_b"}, {}),
        ("reserved_name_wrong_kind", {"codec": "plain", "kernel": "kernel"}, {}),
        ("reserved_llm_prefix", {"llm_extra": "plain"}, {}),
        ("reserved_names_for_their_kinds", {**kernel_members, "llm_b": "llm"}, {}),
        ("invalid_instance_name", {"Bad-Name": "plain"}, {}),
        ("invalid_instance_name_wire_separator", {"a__b": "plain"}, {}),
        ("first_error_is_the_bind", {"social": "social"}, {("social", "identity"): "nobody"}),
        ("first_error_by_instance_name", {"wants_probe": "wants_probe", "social": "social"}, {}),
    ]
    out = []
    for name, instances, binds in cases:
        plan = {inst: functors[fid] for inst, fid in instances.items()}
        used = sorted({f.id for f in plan.values()})
        out.append({
            "name": name,
            "catalog": [_functor_dict(functors[fid]) for fid in used],
            "plan": plan_dict(plan, binds),
            "expected": check_plan(plan, binds),
        })  # fmt: skip
    return out


def golden_json() -> str:
    """The golden set as the file holds it: a list of cases, sorted keys, indented."""
    return json.dumps(golden_cases(), sort_keys=True, indent=2, ensure_ascii=False) + "\n"
