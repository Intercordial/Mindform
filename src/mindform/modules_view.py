"""What a mind is made of: its modules, their interfaces and dependencies, its genome and its context churn.

`snapshot(mind)` builds a JSON-serializable view in a deterministic order. The mind writes it to
`state/modules.json` at start, after its composition or design changed, and after every activation;
`mindform modules <name>` renders it as a text tree or as a self-contained HTML page (an inline SVG
layered graph, no external scripts).
"""

from __future__ import annotations

import html
import json
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mindform.env.base import to_wire
from mindform.genome import KERNEL, PINNED

if TYPE_CHECKING:
    from mindform.mind import Mind

SNAPSHOT_FILE = "modules.json"
ROLE_ORDER = ("inner", "channel", "sense", "body", "tool", "other")
ROLES = {
    **dict.fromkeys(("voice", "vision", "glance", "watch"), "sense"),
    **dict.fromkeys(("world", "xirang"), "body"),
    **dict.fromkeys(("user", "social"), "channel"),
    **dict.fromkeys(("computer", "board", "library", "claude_code"), "tool"),
    **dict.fromkeys(("self", "time", "design", "context", "identity"), "inner"),
}


def role(name: str) -> str:
    return ROLES.get(name, "other")


# ---- snapshot ----------------------------------------------------------------------------------------


def _safe(fn: Any, default: Any) -> Any:
    try:
        return fn()
    except Exception:  # noqa: BLE001 - one odd module must not hide the others
        return default


def _tool_chars(module: Any) -> int:
    """Size of the module's tool schemas as a native-codec request would carry them."""
    total = 0
    for a in module.actions():
        tool = {"name": to_wire(f"{module.name}.{a.name}"), "description": a.description, "input_schema": a.params}
        total += len(json.dumps(tool, ensure_ascii=False, sort_keys=True))
    return total


def _module(m: Any, tuned: dict[str, Any], genome_tunables: dict[str, Any]) -> dict[str, Any]:
    bound = getattr(m, "bound", {})
    requires = []
    for r in sorted(m.requires, key=lambda r: r.name):
        provider = bound.get(r.name)
        requires.append(
            {
                "name": r.name,
                "version": r.version,
                "optional": r.optional,
                "bound_to": provider.name if provider is not None else None,
            }
        )
    streams = [
        {
            "name": s.name,
            "modality": str(s.modality),
            "wake": s.wake,
            "interactive": s.interactive,
            "overflow": s.overflow,
            "description": s.description,
        }
        for s in sorted(_safe(m.streams, []), key=lambda s: s.name)
    ]
    tunables = [
        {
            "name": t.name,
            "default": t.default,
            "minimum": t.minimum,
            "maximum": t.maximum,
            "value": tuned.get(t.key, genome_tunables.get(t.key, t.default)),
            "description": t.description,
        }
        for t in sorted(_safe(m.tunables, []), key=lambda t: t.name)
    ]
    return {
        "name": m.name,
        "version": m.version,
        "role": role(m.name),
        "kernel": m.name in KERNEL,
        "pinned": m.name in PINNED,
        "provides": [{"name": i.name, "version": i.version} for i in sorted(m.provides, key=lambda i: i.name)],
        "requires": requires,
        "deps": sorted({d.name for d in _safe(m.deps, [])}),
        "streams": streams,
        "actions": [
            {"name": a.name, "description": a.description} for a in sorted(_safe(m.actions, []), key=lambda a: a.name)
        ],
        "segments": [
            {"name": d.name, "tier": str(d.tier), "description": d.description}
            for d in sorted(_safe(m.segments, []), key=lambda d: d.name)
        ],
        "tunables": tunables,
        "instructions_chars": len(_safe(m.instructions, None) or ""),
        "tools_chars": _safe(lambda: _tool_chars(m), 0),
    }


def snapshot(mind: Mind) -> dict[str, Any]:
    """The mind's composition, design and context organization (deterministic order; JSON-serializable)."""
    tuned = dict(getattr(mind, "_tuned", {}))
    genome = mind.genome
    modules = [_module(m, tuned, genome.tunables) for m in sorted(mind.env.modules, key=lambda m: m.name)]
    history = []
    for v in _safe(mind.genomes.versions, []):
        g = _safe(lambda v=v: mind.genomes.load(v)[0], None)
        history.append({"version": v, "reason": g.reason if g is not None else "(unreadable)"})
    org = mind.organizer
    policy = org.last_policy  # no side effects, no file reads: what the last organization used (None before one)
    churn = {k: {"renders": v["renders"], "changes": v["changes"]} for k, v in sorted(org.churn.items())}
    return {
        "mind": mind.name,
        "codec": mind.codec_name(),
        "modules": modules,
        "order": [m.name for m in mind.env.modules],
        "genome": {"version": genome.version, "reason": genome.reason, "history": history},
        "organizer": {
            "segments": [{"key": s.key, "tier": str(s.tier), "source": s.source} for s in policy.segments]
            if policy is not None
            else [],
            "churn": churn,
            "problem": org.policy_problem,
        },
        "session": mind.session_info(),
    }


def snapshot_path(state_dir: Path) -> Path:
    return state_dir / SNAPSHOT_FILE


def write_snapshot(mind: Mind) -> Path:
    """Write state/modules.json atomically."""
    path = snapshot_path(mind.home.state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(snapshot(mind), ensure_ascii=False, indent=1, default=str) + "\n"
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return path


# ---- text ---------------------------------------------------------------------------------------------

# control characters (ANSI escape sequences, C1 controls) and bidi overrides: never sent to a terminal
_UNSAFE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")
TEXT_LIMIT = 400


def terminal_safe(text: Any, limit: int = TEXT_LIMIT) -> str:
    """One line of inert text: newlines shown as ⏎, control characters and bidi overrides replaced, length capped.
    Much of a snapshot is written by the mind (genome reasons, organizer.toml keys and sources, its problems)."""
    t = str(text).replace("\r\n", "\n").replace("\r", "\n").replace("\n", " ⏎ ").replace("\t", " ")
    t = _UNSAFE.sub(" ", t)
    return t if len(t) <= limit else t[: limit - 1] + "…"


def _inert(x: Any) -> Any:
    if isinstance(x, str):
        return terminal_safe(x)
    if isinstance(x, dict):
        return {terminal_safe(k): _inert(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_inert(v) for v in x]
    return x


def render_json(snap: dict[str, Any]) -> str:
    """The snapshot as JSON for a terminal: json escapes C0 controls itself; C1 controls and bidi overrides are
    escaped too (they can only occur inside strings, so the result stays valid JSON)."""
    text = json.dumps(snap, ensure_ascii=False, indent=2)
    return _UNSAFE.sub(lambda m: f"\\u{ord(m.group()):04x}", text)


def _iface(d: dict[str, Any]) -> str:
    return f"{d['name']}@{d['version']}"


def _module_lines(m: dict[str, Any]) -> list[str]:
    out = []
    if m["provides"]:
        out.append("provides " + ", ".join(_iface(i) for i in m["provides"]))
    for r in m["requires"]:
        opt = " (optional)" if r["optional"] else ""
        out.append(f"requires {_iface(r)}{opt} → {r['bound_to'] or 'nothing bound'}")
    via = {r["bound_to"] for r in m["requires"]}
    other = [d for d in m["deps"] if d not in via]
    if other:
        out.append("depends on " + ", ".join(other))
    if m["streams"]:
        out.append(
            "streams: "
            + ", ".join(s["name"] + ("" if s["wake"] else " (no wake)") for s in m["streams"])
        )  # fmt: skip
    if m["actions"]:
        out.append("actions: " + ", ".join(a["name"] for a in m["actions"]))
    if m["segments"]:
        out.append("segments: " + ", ".join(f"{s['name']} ({s['tier']})" for s in m["segments"]))
    for t in m["tunables"]:
        out.append(f"tunable {t['name']} = {t['value']} ({t['minimum']}..{t['maximum']})")
    out.append(f"instructions {m['instructions_chars']:,} chars · tools {m['tools_chars']:,} chars")
    return out


def render_text(snap: dict[str, Any]) -> str:
    snap = _inert(snap)  # every string becomes one inert line before it reaches the terminal
    mods = snap["modules"]
    g = snap["genome"]
    actions = sum(len(m["actions"]) for m in mods)
    lines = [
        f"{snap['mind']} — design v{g['version'] or 0} ({snap['codec']} codec), {len(mods)} modules, {actions} actions",
        "start order: " + " → ".join(snap["order"]),
        "",
    ]
    by_role = [(r, [m for m in mods if m["role"] == r]) for r in ROLE_ORDER]
    by_role = [(r, ms) for r, ms in by_role if ms]
    for ri, (r, ms) in enumerate(by_role):
        last_role = ri == len(by_role) - 1
        lines.append(("└── " if last_role else "├── ") + r)
        pad = "    " if last_role else "│   "
        for mi, m in enumerate(ms):
            last = mi == len(ms) - 1
            marks = "".join(f" [{k}]" for k in ("kernel", "pinned") if m[k])
            lines.append(pad + ("└── " if last else "├── ") + m["name"] + marks)
            sub = pad + ("    " if last else "│   ")
            details = _module_lines(m)
            for di, d in enumerate(details):
                lines.append(sub + ("└── " if di == len(details) - 1 else "├── ") + d)
    lines += ["", f"genome: v{g['version'] or 0}" + (f" — {g['reason']}" if g["reason"] else "")]
    for h in g["history"]:
        lines.append(f"  v{h['version']}: {h['reason'] or '-'}")
    org = snap["organizer"]
    lines += ["", "context segments (organizer.toml; renders / changes of cached ones):"]
    if not org["segments"]:
        lines.append("  (not organized since the mind started)")
    kw = max((len(s["key"]) for s in org["segments"]), default=0)
    sw = max((len(s["source"]) for s in org["segments"]), default=0)
    for s in org["segments"]:
        c = org["churn"].get(s["key"])
        stat = f"{c['renders']} / {c['changes']}" if c else ""
        lines.append(f"  {s['tier']:<7} {s['key']:<{kw}}  {s['source']:<{sw}}  {stat}".rstrip())
    if org.get("problem"):
        lines.append(f"  note: {org['problem']}")
    sess = snap.get("session")
    lines += ["", "session: " + (", ".join(f"{k} {v}" for k, v in sess.items()) if sess else "none")]
    return "\n".join(lines)


# ---- HTML ---------------------------------------------------------------------------------------------

NODE_W, NODE_H, GAP_X, GAP_Y, PAD, TOP = 132, 46, 76, 12, 12, 8
# on narrow screens the graph shrinks to fit, but not below 70% (or 300 px): then it scrolls inside its card
MIN_SCALE, MIN_GRAPH_W = 0.7, 300


def layout(snap: dict[str, Any]) -> tuple[dict[str, tuple[float, float]], float, float]:
    """Layered layout, consumers left of their providers: layer 0 (no dependencies) is the rightmost column.
    Returns node positions (top-left), width and height."""
    mods = {m["name"]: m for m in snap["modules"]}
    deps = {n: [d for d in m["deps"] if d in mods] for n, m in mods.items()}
    layer: dict[str, int] = {}

    def depth(n: str, seen: tuple[str, ...] = ()) -> int:
        if n not in layer:
            ds = [d for d in deps[n] if d not in seen]  # a cycle cannot form a composition; be safe anyway
            layer[n] = 1 + max((depth(d, (*seen, n)) for d in ds), default=-1)
        return layer[n]

    for n in sorted(mods):
        depth(n)
    top = max(layer.values(), default=0)
    pos: dict[str, tuple[float, float]] = {}
    rank = {r: i for i, r in enumerate(ROLE_ORDER)}
    for k in range(top + 1):
        x = PAD + (top - k) * (NODE_W + GAP_X)
        names = [n for n in mods if layer[n] == k]
        if k == 0:
            want = {n: 0.0 for n in names}
            names.sort(key=lambda n: (rank[mods[n]["role"]], n))
        else:  # near the providers they use
            want = {n: sum(pos[d][1] for d in deps[n]) / len(deps[n]) for n in names}
            names.sort(key=lambda n: (want[n], n))
        y = TOP
        for n in names:
            y = max(y, want[n])
            pos[n] = (x, y)
            y += NODE_H + GAP_Y
    width = PAD * 2 + (top + 1) * NODE_W + top * GAP_X
    height = max((p[1] for p in pos.values()), default=0) + NODE_H + TOP * 2
    return pos, width, height


def _e(text: Any) -> str:
    return html.escape(str(text), quote=True)


def _svg(snap: dict[str, Any]) -> str:
    pos, width, height = layout(snap)
    mods = {m["name"]: m for m in snap["modules"]}
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.0f} {height:.0f}" '
        f'style="max-width:{width:.0f}px;min-width:{max(min(width, MIN_GRAPH_W), width * MIN_SCALE):.0f}px" '
        'role="group" aria-label="module dependency graph">',
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
        'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" class="arrowhead"/></marker></defs>',
    ]
    edges, labels = [], []
    for name in sorted(mods):
        m = mods[name]
        via = {r["bound_to"]: _iface(r) for r in m["requires"] if r["bound_to"]}
        for d in m["deps"]:
            if d not in pos:
                continue
            (x1, y1), (x2, y2) = pos[name], pos[d]
            sx, sy = x1 + NODE_W, y1 + NODE_H / 2
            tx, ty = x2, y2 + NODE_H / 2
            mx = (sx + tx) / 2
            edges.append(
                f'<path class="edge" d="M{sx:.0f},{sy:.0f} C{mx:.0f},{sy:.0f} {mx:.0f},{ty:.0f} {tx - 2:.0f},{ty:.0f}" '
                f'marker-end="url(#arrow)"><title>{_e(name)} → {_e(d)}</title></path>'
            )
            if d in via:
                ly = (sy + ty) / 2 - 4
                labels.append(
                    f'<text class="elabel" x="{mx:.0f}" y="{ly:.0f}" text-anchor="middle">{_e(via[d])}</text>'
                )
    parts += edges + labels
    for name in sorted(mods):
        m = mods[name]
        x, y = pos[name]
        cls = f"node role-{m['role']}" + (" kernel" if m["kernel"] else "") + (" pinned" if m["pinned"] else "")
        mark = "kernel" if m["kernel"] else "pinned" if m["pinned"] else ""
        ring = f'<rect class="ring" x="3" y="3" width="{NODE_W - 6}" height="{NODE_H - 6}" rx="6"/>'
        pin = f'<circle class="pin" cx="{NODE_W - 10}" cy="10" r="4"/>'
        sub = m["role"] + (f" · {mark}" if mark else "")
        n = len(m["actions"])
        tip = f"{name}: {n} action{'s' if n != 1 else ''}"
        parts.append(
            f'<g class="{cls}" data-module="{_e(name)}" tabindex="0" role="button" aria-label="{_e(name)}" '
            f'transform="translate({x:.0f},{y:.0f})">'
            f'<title>{_e(tip)}</title><rect class="box" width="{NODE_W}" height="{NODE_H}" rx="8"/>'
            + (ring if m["kernel"] else "")
            + (pin if m["pinned"] else "")
            + f'<text class="name" x="12" y="20">{_e(name)}</text>'
            f'<text class="sub" x="12" y="36">{_e(sub)}</text></g>'
        )  # fmt: skip
    parts.append("</svg>")
    return "".join(parts)


def _list(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>" if items else '<p class="muted">none</p>'


def _details(m: dict[str, Any]) -> str:
    flags = [f for f in ("kernel", "pinned") if m[f]]
    rows = [
        ("role", m["role"]),
        ("version", m["version"]),
        ("flags", ", ".join(flags) or "—"),
        ("instructions", f"{m['instructions_chars']:,} chars"),
        ("tool schemas", f"{m['tools_chars']:,} chars"),
    ]
    out = [f'<section class="panel" id="d-{_e(m["name"])}" hidden>', f"<h3>{_e(m['name'])}</h3>", '<dl class="kv">']
    out += [f"<dt>{_e(k)}</dt><dd>{_e(v)}</dd>" for k, v in rows]
    out.append("</dl>")
    out.append("<h4>Interfaces</h4>")
    ifaces = [f"provides <code>{_e(_iface(i))}</code>" for i in m["provides"]]
    for r in m["requires"]:
        opt = " (optional)" if r["optional"] else ""
        ifaces.append(f"requires <code>{_e(_iface(r))}</code>{opt} → {_e(r['bound_to'] or 'nothing bound')}")
    via = {r["bound_to"] for r in m["requires"]}
    ifaces += [f"depends on {_e(d)}" for d in m["deps"] if d not in via]
    out.append(_list(ifaces))
    out.append("<h4>Streams</h4>")
    out.append(
        _list(
            [
                f'<code>{_e(s["name"])}</code> <span class="muted">{_e(s["modality"])} · {_e(s["overflow"])}'
                + (" · wakes" if s["wake"] else "")
                + (" · interactive" if s["interactive"] else "")
                + "</span>"
                + (f"<br>{_e(s['description'])}" if s["description"] else "")
                for s in m["streams"]
            ]
        )
    )
    out.append("<h4>Actions</h4>")
    out.append(_list([f"<code>{_e(a['name'])}</code> {_e(a['description'])}" for a in m["actions"]]))
    out.append("<h4>Context segments</h4>")
    out.append(
        _list(
            [
                f'<code>module:{_e(m["name"])}/{_e(s["name"])}</code> <span class="muted">{_e(s["tier"])}</span> '
                f"{_e(s['description'])}"
                for s in m["segments"]
            ]
        )
    )
    out.append("<h4>Tunables</h4>")
    out.append(
        _list(
            [
                f'<code>{_e(t["name"])}</code> = {_e(t["value"])} <span class="muted">(default {_e(t["default"])}, '
                f"{_e(t['minimum'])}..{_e(t['maximum'])})</span>"
                + (f"<br>{_e(t['description'])}" if t["description"] else "")
                for t in m["tunables"]
            ]
        )
    )
    out.append("</section>")
    return "".join(out)


def _table(head: list[str], rows: list[list[str]], num: tuple[int, ...] = ()) -> str:
    if not rows:
        return '<p class="muted">none yet</p>'
    th = "".join(f"<th{' class=num' if i in num else ''}>{_e(h)}</th>" for i, h in enumerate(head))
    body = "".join(
        "<tr>" + "".join(f"<td{' class=num' if i in num else ''}>{c}</td>" for i, c in enumerate(r)) + "</tr>"
        for r in rows
    )
    return f'<div class="scroll"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


CSS = (
    """
:root{--bg:#f7f7f5;--panel:#ffffff;--fg:#1d1f23;--muted:#666b73;--line:#d9dbe0;--edge:#8a8f98;--focus:#1a73e8;
--inner:#6a4fc0;--inner-bg:#efeafc;--channel:#0b7f78;--channel-bg:#dff4f1;--sense:#9a6206;--sense-bg:#fcf0d9;
--body:#b0365c;--body-bg:#fce4eb;--tool:#2b5fc4;--tool-bg:#e3ebfb;--other:#5f6670;--other-bg:#eceef1}
@media (prefers-color-scheme:dark){:root{--bg:#15171b;--panel:#1d2025;--fg:#e8e9ec;--muted:#9da3ad;--line:#33373e;
--edge:#7d838d;--focus:#8ab4f8;--inner:#ab97f2;--inner-bg:#2a2442;--channel:#4fc9c0;--channel-bg:#173430;
--sense:#e3a94f;--sense-bg:#3a2d15;--body:#ee84a3;--body-bg:#3e1e29;--tool:#80a9f2;--tool-bg:#1c2942;
--other:#a6acb5;--other-bg:#272b31}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
header,main{max-width:1180px;margin:0 auto;padding:16px}
header{padding-bottom:0}
h1{font-size:20px;margin:0 0 4px}
h2{font-size:15px;margin:24px 0 8px}
h3{font-size:16px;margin:0 0 8px}
h4{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);margin:14px 0 4px}
.muted{color:var(--muted)}
code{font:12px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace}
.top{display:grid;grid-template-columns:minmax(0,1fr) minmax(260px,380px);gap:16px;align-items:start}
@media (max-width:760px){.top{grid-template-columns:minmax(0,1fr)}}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px}
.graph{overflow-x:auto}
.graph svg{display:block;width:100%;height:auto}
.legend{display:flex;flex-wrap:wrap;gap:6px 12px;margin:0 0 8px;font-size:12px;color:var(--muted)}
.chip{display:inline-flex;align-items:center;gap:5px}
.chip i{width:11px;height:11px;border-radius:3px;border:2px solid;display:inline-block}
.edge{fill:none;stroke:var(--edge);stroke-width:1.4}
.arrowhead{fill:var(--edge)}
.elabel{font-size:11px;fill:var(--muted);paint-order:stroke;stroke:var(--panel);stroke-width:4px}
.node{cursor:pointer;outline:none}
.node .box{stroke-width:1.6}
.node .ring{fill:none;stroke-width:1.2}
.node .name{font-weight:600;font-size:13px;fill:var(--fg)}
.node .sub{font-size:11px;fill:var(--muted)}
.node:hover .box,.node:focus-visible .box{stroke-width:2.6}
.node.selected .box{stroke:var(--focus);stroke-width:3}
.pin{fill:var(--fg)}
"""
    + "".join(
        f".role-{r} .box{{fill:var(--{r}-bg);stroke:var(--{r})}}.role-{r} .ring{{stroke:var(--{r})}}"
        f".chip.role-{r} i{{background:var(--{r}-bg);border-color:var(--{r})}}"
        for r in ROLE_ORDER
    )
    + """
.panel ul{margin:0;padding-left:18px}.panel li{margin:2px 0}
.kv{display:grid;grid-template-columns:auto 1fr;gap:2px 12px;margin:0}.kv dt{color:var(--muted)}.kv dd{margin:0}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;background:var(--panel);border:1px solid var(--line);border-radius:10px}
th,td{text-align:left;padding:6px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;color:var(--muted);font-weight:600}
tr:last-child td{border-bottom:none}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
"""
)

JS = """
(function(){
  var nodes=document.querySelectorAll('.node');
  function show(name){
    document.querySelectorAll('.panel').forEach(function(p){p.hidden=p.id!=='d-'+name;});
    nodes.forEach(function(n){n.classList.toggle('selected',n.getAttribute('data-module')===name);});
  }
  nodes.forEach(function(n){
    n.addEventListener('click',function(){show(n.getAttribute('data-module'));});
    n.addEventListener('keydown',function(e){
      if(e.key==='Enter'||e.key===' '){e.preventDefault();show(n.getAttribute('data-module'));}
    });
  });
  if(nodes.length){document.getElementById('hint').hidden=true;show(nodes[0].getAttribute('data-module'));}
})();
"""


def render_html(snap: dict[str, Any]) -> str:
    mods = snap["modules"]
    g = snap["genome"]
    org = snap["organizer"]
    actions = sum(len(m["actions"]) for m in mods)
    legend = "".join(
        f'<span class="chip role-{r}"><i></i>{r}</span>' for r in ROLE_ORDER if any(m["role"] == r for m in mods)
    )
    legend += (
        '<span class="chip">inner ring = kernel (added by the mind)</span>'
        '<span class="chip">dot = pinned (the genome cannot remove it)</span>'
        '<span class="chip">arrow: requires interface@version → provider</span>'
    )
    history = [
        [
            str(h["version"]) + (" (current)" if h["version"] == g["version"] else ""),
            _e(h["reason"] or "-"),
        ]
        for h in g["history"]
    ]
    churn = org["churn"]
    seg_rows = []
    for s in org["segments"]:
        c = churn.get(s["key"])
        seg_rows.append(
            [
                f"<code>{_e(s['key'])}</code>",
                _e(s["tier"]),
                f"<code>{_e(s['source'])}</code>",
                str(c["renders"]) if c else "",
                str(c["changes"]) if c else "",
            ]
        )
    sess = snap.get("session")
    session = (
        '<dl class="kv card">' + "".join(f"<dt>{_e(k)}</dt><dd>{_e(v)}</dd>" for k, v in sess.items()) + "</dl>"
        if sess
        else '<p class="muted">no conversation session right now</p>'
    )
    problem = f'<p class="muted">organizer note: {_e(org["problem"])}</p>' if org.get("problem") else ""
    order = " → ".join(_e(n) for n in snap["order"])
    summary = f"design v{_e(g['version'] or 0)} · {_e(snap['codec'])} codec · {len(mods)} modules · {actions} actions"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Modules of {_e(snap["mind"])}</title>
<style>{CSS}</style>
</head>
<body>
<header>
<h1>Modules of {_e(snap["mind"])}</h1>
<p class="muted">{summary}</p>
</header>
<main>
<div class="top">
<section class="card graph" aria-label="dependency graph">
<div class="legend">{legend}</div>
{_svg(snap)}
</section>
<aside class="card" aria-live="polite">
<p class="muted" id="hint" style="margin-top:0">Select a module in the graph.</p>
{"".join(_details(m) for m in mods)}
</aside>
</div>
<p class="muted">Start order: {order}</p>
<h2>Design history (genome)</h2>
{_table(["version", "reason"], history, num=(0,))}
<h2>Context segments and churn</h2>
<p class="muted">Renders and changes are counted for cached (stable and semi) segments since the mind started.</p>
{_table(["key", "tier", "source", "renders", "changes"], seg_rows, num=(3, 4))}
{problem}
<h2>Conversation session</h2>
{session}
</main>
<script>{JS}</script>
</body>
</html>
"""
