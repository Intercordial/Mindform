#!/usr/bin/env python3
"""The statements digest of the Lean spec (M12 §1 "陈述由用户审"): every definition and every theorem statement
of `spec/lean/Mindform/**`, with docstrings, without proofs — what the user reviews.

    uv run python spec/lean/scripts/statements.py > docs/reports/M12-statements.md
    uv run python spec/lean/scripts/statements.py --axioms runs/axioms.txt    # reuse a saved Axioms.lean output
    uv run python spec/lean/scripts/statements.py --no-axioms                 # sources only (axioms left "?")

Deterministic: the output is a function of the Lean sources, the output of `scripts/Axioms.lean` (run through
`lake env lean --run`, which needs the project built: `lake build`) and the optional hand-written file
`docs/reports/M12-divergences.md` (appended verbatim, for the notes of the agents' reports). `scripts/accept_m12.py`
checks that the committed digest is byte-identical to a fresh run.

What is extracted, per model file (`Golden/*` are exporters, not the model):
  * every `structure` / `inductive` (header and body: fields or constructors with their docstrings, `deriving`
    dropped), every `def` / `abbrev` / `opaque` / `axiom` (signature only; a binder-free short constant keeps
    its value); `private` declarations, `instance`s and `#guard`s are skipped (the `#guard`s are counted);
  * every `theorem`: the full statement (signature, proof stripped), its docstring, the section variables it
    depends on, whether it is proved or uses `sorry`, and the axioms beyond Lean's own that its proof depends on.
    A theorem named in the file's index docstring is a statement of the spec; the rest are helper lemmas and
    are listed after them.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEAN = HERE.parent
ROOT = LEAN.parents[1]
MODEL_FILES = [
    "Mindform/Module.lean",
    "Mindform/Definition.lean",
    "Mindform/Canon.lean",
    "Mindform/Xirang/Registry.lean",
    "Mindform/Xirang/Plot.lean",
]
EXPORTER_FILES = [
    "Golden.lean",
    "Golden/Json.lean",
    "Golden/Module.lean",
    "Golden/Definition.lean",
    "Mindform/Xirang/Golden.lean",
]
GOLDEN_TESTS = [
    "packages/kit/kit_tests/test_lean_golden_canon.py",
    "packages/mind/mind_tests/test_lean_golden_definition.py",
    "packages/xirang/xirang_tests/test_lean_golden_registry.py",
    "packages/xirang/xirang_tests/test_lean_golden_plot.py",
    "apps/house/house_tests/test_lean_golden_modules.py",
]
EXTRA = ROOT / "docs" / "reports" / "M12-divergences.md"
LEAN_OWN_AXIOMS = {"propext", "Quot.sound", "Classical.choice"}
KINDS = ("theorem", "def", "abbrev", "structure", "inductive", "axiom", "opaque", "instance", "class")
MODIFIERS = ("private", "protected", "noncomputable", "partial", "unsafe")
DECL = re.compile(
    r"^(?P<mods>(?:(?:"
    + "|".join(MODIFIERS)
    + r")\s+|@\[[^\]]*\]\s+)*)(?P<kind>"
    + "|".join(KINDS)
    + r")\s+(?P<name>[^\s:({\[⟨]+)"
)
OPEN, CLOSE = "([{⟨«", ")]}⟩»"


# ---- the source model --------------------------------------------------------------------------------------
@dataclass
class Decl:
    file: str
    line: int
    kind: str
    name: str
    full: str
    doc: str
    signature: str
    body: str
    group: str
    section: str
    variables: list[str]
    sorry: bool = False
    axioms: list[str] | None = None


@dataclass
class LeanFile:
    path: str
    header: str = ""
    decls: list[Decl] = field(default_factory=list)
    guards: int = 0
    comments: list[tuple[int, str]] = field(default_factory=list)  # (line, text) of every docstring / comment


def strip_comment_block(text: str) -> str:
    """The text of a `/-- ... -/` or `/-! ... -/` block, without its delimiters."""
    text = text.strip()
    for start in ("/--", "/-!", "/-"):
        if text.startswith(start):
            text = text[len(start) :]
            break
    if text.endswith("-/"):
        text = text[:-2]
    return text.strip()


def flatten(doc: str) -> str:
    return " ".join(line.strip() for line in doc.splitlines() if line.strip())


def code_text(line: str) -> str:
    """A line without its trailing `--` comment and with string / char literals blanked (for depth tracking)."""
    out = []
    i = 0
    in_str = False
    while i < len(line):
        c = line[i]
        if in_str:
            if c == "\\":
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
        elif (
            c == "'"
            and i + 2 < len(line)
            and (line[i + 2] == "'" or (line[i + 1] == "\\" and i + 3 < len(line) and line[i + 3] == "'"))
        ):
            i += 3 if line[i + 2] == "'" else 4
            out.append("'c'")
            continue
        elif line.startswith("--", i):
            break
        else:
            out.append(c)
        i += 1
    return "".join(out)


def depth_after(text: str, depth: int) -> int:
    for c in code_text(text):
        if c in OPEN:
            depth += 1
        elif c in CLOSE:
            depth -= 1
    return depth


def split_signature(lines: list[str], kind: str) -> tuple[list[str], list[str]]:
    """(signature lines, body lines): the signature ends at `:=` / `where` at bracket depth 0, or at the first
    pattern-matching alternative (`| ...`) at depth 0; `structure` / `inductive` headers end at `where`."""
    sig: list[str] = []
    depth = 0
    for i, raw in enumerate(lines):
        text = code_text(raw)
        if i > 0 and depth == 0 and text.strip().startswith("|"):
            return sig, lines[i:]
        # scan for `:=` / `where` at bracket depth 0 inside this line (the line may start inside a bracket)
        d = depth
        j = 0
        while j < len(text):
            c = text[j]
            if c in OPEN:
                d += 1
            elif c in CLOSE:
                d -= 1
            elif d == 0 and text.startswith(":=", j):
                sig.append(raw[:j].rstrip())
                return sig, [raw[j:]] + lines[i + 1 :]
            elif (
                d == 0
                and re.match(r"where\b", text[j:])
                and (j == 0 or not (text[j - 1].isalnum() or text[j - 1] in "_.'"))
            ):
                if kind in ("structure", "inductive", "class"):
                    sig.append(raw[:j].rstrip() + " where")
                else:
                    sig.append(raw[:j].rstrip())
                return sig, [raw[j + 5 :]] + lines[i + 1 :]
            j += 1
        sig.append(raw.rstrip())
        depth = d
    return sig, []


def clean_body(body: list[str]) -> str:
    """A structure / inductive body: fields or constructors with their docstrings, `deriving` dropped."""
    out = []
    for raw in body:
        s = raw.strip()
        if not s or s.startswith("deriving"):
            continue
        out.append(raw.rstrip())
    return "\n".join(out)


def parse_file(rel: str) -> LeanFile:
    lines = (LEAN / rel).read_text(encoding="utf-8").splitlines()
    f = LeanFile(path=rel)
    stack: list[tuple[str, str, list[str]]] = []  # (kind, name, variables)
    pending_doc = ""
    pending_doc_line = 0
    group = ""
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        s = line.strip()
        if s.startswith("/-"):
            # a comment block (nested comments allowed)
            start = i
            depth = 0
            buf: list[str] = []
            while i < n:
                buf.append(lines[i])
                depth += lines[i].count("/-") - lines[i].count("-/")
                i += 1
                if depth <= 0:
                    break
            text = "\n".join(buf)
            content = strip_comment_block(text)
            if s.startswith("/-!") and content.startswith("#"):  # a heading comment: the text after its title
                content = content.split("\n", 1)[1].strip() if "\n" in content else ""
            f.comments.append((start + 1, content))
            if s.startswith("/--"):
                pending_doc = strip_comment_block(text)
                pending_doc_line = start + 1
            elif s.startswith("/-!"):
                content = strip_comment_block(text)
                if not f.header and content.startswith("#"):
                    f.header = content
                else:
                    first = content.splitlines()[0].strip() if content else ""
                    group = first.lstrip("#").strip() if first.startswith("#") else first
                pending_doc = ""
            continue
        if not s or s.startswith("--"):
            if s.startswith("--"):
                f.comments.append((i + 1, s[2:].strip()))
            i += 1
            continue
        if s.startswith("#guard"):
            f.guards += 1
            pending_doc = ""
            # a #guard may span lines (a `match` with alternatives): skip its indented continuation
            i += 1
            while i < n and lines[i].startswith(" ") and lines[i].strip():
                i += 1
            continue
        if s.startswith("namespace "):
            stack.append(("namespace", s.split()[1], []))
            i += 1
            continue
        if s.startswith("section"):
            parts = s.split()
            stack.append(("section", parts[1] if len(parts) > 1 else "", []))
            i += 1
            continue
        if s == "mutual":
            stack.append(("mutual", "", []))
            i += 1
            continue
        if s.startswith("variable "):
            for k in range(len(stack) - 1, -1, -1):
                if stack[k][0] == "section":
                    stack[k][2].append(s[len("variable ") :].strip())
                    break
            i += 1
            continue
        if s == "end" or s.startswith("end "):
            name = s[3:].strip()
            for k in range(len(stack) - 1, -1, -1):
                if (name and stack[k][1] == name and stack[k][0] != "mutual") or (
                    not name and stack[k][0] in ("mutual", "section") and not stack[k][1]
                ):
                    del stack[k:]
                    break
            else:
                if stack:
                    stack.pop()
            i += 1
            continue
        m = DECL.match(s)
        if not m:
            pending_doc = ""
            i += 1
            continue
        # the declaration's lines: until the next column-0 line that starts something else
        j = i + 1
        while j < n:
            t = lines[j]
            if t and not t[0].isspace() and not t.startswith(("where", "|", "deriving")):
                break
            j += 1
        decl_lines = lines[i:j]
        while decl_lines and not decl_lines[-1].strip():
            decl_lines.pop()
        kind = m.group("kind")
        name = m.group("name")
        mods = m.group("mods") or ""
        if kind in ("instance", "class") or "private" in mods:
            pending_doc = ""
            i = j
            continue
        namespaces = [e[1] for e in stack if e[0] == "namespace"]
        section = next((e[1] for e in reversed(stack) if e[0] == "section" and e[1]), "")
        variables = [v for e in stack if e[0] == "section" for v in e[2]]
        sig_lines, body_lines = split_signature(decl_lines, kind)
        first = re.sub(r"^\s*(?:" + "|".join(MODIFIERS) + r")\s+", "", sig_lines[0]) if sig_lines else s
        first = re.sub(r"^@\[[^\]]*\]\s*", "", first)
        if kind in ("structure", "inductive"):
            signature = "\n".join([first] + sig_lines[1:])
            body = clean_body(body_lines)
            signature = signature + ("\n" + body if body else "")
        elif kind == "abbrev":
            signature = (
                "\n".join([first] + sig_lines[1:]).rstrip() + " " + " ".join(b.strip() for b in body_lines)
            ).rstrip()
        else:
            signature = "\n".join([first] + sig_lines[1:]).rstrip()
            binder_free = ":" in first and not re.search(r"[({\[⟨]", first.split(":", 1)[0])
            if kind == "def" and binder_free and body_lines and not any(b.strip().startswith("|") for b in body_lines):
                if len(body_lines) <= 4:
                    signature = (signature + " " + "\n".join(b.rstrip() for b in body_lines).strip()).rstrip()
                else:
                    signature += f"  -- (value omitted: {len(body_lines)} lines, see the source)"
        body_text = "\n".join(body_lines)
        doc = pending_doc if pending_doc and pending_doc_line < i + 1 else ""
        f.decls.append(
            Decl(
                file=rel,
                line=i + 1,
                kind=kind,
                name=name,
                full=".".join([*namespaces, name]),
                doc=doc,
                signature=signature,
                body=body_text,
                group=group,
                section=section,
                variables=variables,
                sorry=bool(re.search(r"\bsorry\b", re.sub(r"--.*", "", body_text))),
            )
        )
        pending_doc = ""
        i = j
    return f


# ---- axioms -------------------------------------------------------------------------------------------------
def run_axioms() -> str:
    env = {k: v for k, v in os.environ.items() if k != "LEAN_PATH"}
    r = subprocess.run(
        ["lake", "env", "lean", "--run", "scripts/Axioms.lean"], cwd=LEAN, capture_output=True, text=True, env=env
    )
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        raise SystemExit("scripts/Axioms.lean failed (run `lake build` in spec/lean first)")
    return r.stdout


def parse_axioms(text: str) -> tuple[dict[str, list[str]], list[str]]:
    per: dict[str, list[str]] = {}
    declared: list[str] = []
    for line in text.splitlines():
        if line.startswith("declared axioms:"):
            declared = re.findall(r"[A-Za-z_][\w.?']*", line.split(":", 1)[1])
        elif ": [" in line and not line.startswith("theorems:"):
            name, rest = line.split(": [", 1)
            per[name.strip()] = re.findall(r"[A-Za-z_][\w.?']*", rest.rstrip("]"))
    return per, declared


# ---- rendering ----------------------------------------------------------------------------------------------
def index_names(header: str) -> set[str]:
    """The names the file's index docstring calls its own: backticked names outside a "Helper lemmas" paragraph."""
    names: set[str] = set()
    for para in re.split(r"\n\s*\n|\n(?=\* )", header):
        if "Helper lemmas" in para or "helper lemmas" in para:
            continue
        for m in re.finditer(r"`([^`]+)`", para):
            for part in re.split(r"[\s,/]+", m.group(1)):
                part = part.strip("()")
                if part:
                    names.add(part.rsplit(".", 1)[-1])
    return names


def axioms_note(d: Decl) -> str:
    if d.axioms is None:
        return "axioms: ?"
    beyond = [a for a in d.axioms if a not in LEAN_OWN_AXIOMS]
    if not beyond:
        return "proved; axioms beyond Lean's own: none"
    if "sorryAx" in beyond:
        return "**sorry** (unproved); axioms: " + ", ".join(beyond)
    return "proved; axioms beyond Lean's own: " + ", ".join(f"`{a}`" for a in beyond)


def code(block: str) -> str:
    return "```lean\n" + block.rstrip() + "\n```"


def render_theorem(d: Decl, heading: bool) -> list[str]:
    out = []
    if heading:
        out.append(f"#### `{d.name}` — {axioms_note(d)}")
        out.append("")
        if d.doc:
            out.append(d.doc)
            out.append("")
    else:
        out.append(f"- **`{d.name}`** — {axioms_note(d)}" + (f"  \n  {flatten(d.doc)}" if d.doc else ""))
        out.append("")
    out.append(code(d.signature))
    if d.variables:
        out.append(f"_Section `{d.section}`; variables in scope: `{' '.join(d.variables)}`._")
    out.append("")
    return out


def render_definition(d: Decl) -> list[str]:
    label = {
        "structure": "structure",
        "inductive": "inductive",
        "def": "def",
        "abbrev": "abbrev",
        "opaque": "opaque",
        "axiom": "axiom",
    }[d.kind]
    head = f"- `{d.name}` ({label})"
    if d.doc:
        head += " — " + flatten(d.doc)
    return [head, "", code(d.signature), ""]


def by_group(decls: list[Decl]) -> list[tuple[str, list[Decl]]]:
    groups: list[tuple[str, list[Decl]]] = []
    for d in decls:
        if groups and groups[-1][0] == d.group:
            groups[-1][1].append(d)
        else:
            groups.append((d.group, [d]))
    return groups


def sentences_with(text: str, words: tuple[str, ...]) -> list[str]:
    """The sentences of a comment that mention one of the words (paragraphs, bullets and headings kept apart)."""
    out = []
    for para in re.split(r"\n\s*\n|\n(?=\s*(?:[*#-]|\d+\.)\s)", text):
        flat = flatten(para)
        if flat.startswith("#"):
            continue
        out += [s.strip() for s in re.split(r"(?<=\.)\s+(?=[A-Z`(*])", flat) if any(w in s for w in words)]
    return out


def divergences(files: list[LeanFile]) -> list[str]:
    out = []
    for f in files:
        for line, text in f.comments:
            for s in sentences_with(text, ("Python",)):
                out.append(f"- `spec/lean/{f.path}:{line}` — {s}")
    for rel in GOLDEN_TESTS:
        path = ROOT / rel
        if not path.exists():
            continue
        m = re.match(r'\s*"""(.*?)"""', path.read_text(encoding="utf-8"), re.S)
        if m:
            for s in sentences_with(m.group(1), ("stand-in", "re-sign", "Lean holds", "mapped onto")):
                out.append(f"- `{rel}` — {s}")
    return out


def render(files: list[LeanFile], declared: list[str], generated: list[str], have_axioms: bool) -> str:
    out: list[str] = []
    all_decls = [d for f in files for d in f.decls]
    theorems = [d for d in all_decls if d.kind == "theorem"]
    definitions = [d for d in all_decls if d.kind != "theorem"]
    main_names = {f.path: index_names(f.header) for f in files}
    is_main = {id(d): d.name.rsplit(".", 1)[-1] in main_names[d.file] or d.name in main_names[d.file] for d in theorems}
    sorries = [d for d in theorems if d.sorry or (d.axioms and "sorryAx" in d.axioms)]
    seps = [d for d in theorems if re.search(r"\(sep\s*:", d.signature)]
    out.append("# M12 — the Lean specification: definitions and theorem statements")
    out.append("")
    out.append(
        "Generated by `spec/lean/scripts/statements.py` from `spec/lean/Mindform/**` and the output of "
        "`spec/lean/scripts/Axioms.lean` (regenerate: `uv run python spec/lean/scripts/statements.py > "
        "docs/reports/M12-statements.md`). Proofs are stripped; every `theorem` is listed with its statement, the "
        "theorems the files' index docstrings name are the statements of the spec, the rest are helper lemmas. "
        "`def`s show their signature (a binder-free constant keeps its value); `structure`s and `inductive`s their "
        "fields and constructors. Lean's own axioms (`propext`, `Quot.sound`, `Classical.choice`) are not listed "
        "per theorem."
    )
    out.append("")
    out.append("## Summary")
    out.append("")
    out.append("| file | definitions | theorems of the spec | helper lemmas | `sorry` | `#guard` checks |")
    out.append("|---|---|---|---|---|---|")
    for f in files:
        th = [d for d in f.decls if d.kind == "theorem"]
        mains = [d for d in th if is_main[id(d)]]
        srr = [d for d in th if d in sorries]
        ndefs = len([d for d in f.decls if d.kind != "theorem"])
        out.append(f"| `{f.path}` | {ndefs} | {len(mains)} | {len(th) - len(mains)} | {len(srr)} | {f.guards} |")
    mains_total = sum(1 for d in theorems if is_main[id(d)])
    guards = sum(f.guards for f in files)
    out.append(
        f"| **total** | **{len(definitions)}** | **{mains_total}** | **{len(theorems) - mains_total}** | "
        f"**{len(sorries)}** | **{guards}** |"
    )
    out.append("")
    out.append(
        f"Counts: {len(definitions)} definitions, {len(theorems)} theorems ({mains_total} of the spec, "
        f"{len(theorems) - mains_total} helper lemmas), {len(sorries)} sorry."
    )
    out.append("")
    # axioms
    out.append("## Axioms")
    out.append("")
    if not have_axioms:
        out.append("_(axioms not computed: run without `--no-axioms`)_")
        out.append("")
    out.append(
        "Declared by the spec (`#print axioms` over every theorem; `scripts/lean_check.sh` prints the full table): "
        + (", ".join(f"`{a}`" for a in declared) or "none")
        + "."
    )
    out.append("")
    for d in definitions:
        if d.kind == "axiom":
            out.append(f"- `{d.full}` — {flatten(d.doc)}")
            out.append("")
            out.append(code(d.signature))
            users = sorted(t.full for t in theorems if t.axioms and d.full in t.axioms)
            out.append("")
            out.append(
                f"  Theorems whose proof depends on it ({len(users)}): " + ", ".join(f"`{u}`" for u in users) + "."
            )
            out.append("")
    other = sorted(
        {
            a
            for t in theorems
            for a in (t.axioms or [])
            if a not in LEAN_OWN_AXIOMS and a not in declared and a != "sorryAx"
        }
    )
    out.append(
        "Axioms used by some theorem that are neither Lean's own nor declared by the spec: "
        + (", ".join(f"`{a}`" for a in other) if other else "none")
        + "."
    )
    out.append("")
    if generated:
        out.append(
            "Theorems Lean generated for definitions (listed by `Axioms.lean`, not in the sources): "
            + ", ".join(f"`{g}`" for g in generated)
            + "."
        )
        out.append("")
    out.append("## `sorry` (stated, not proved)")
    out.append("")
    if sorries:
        for d in sorries:
            out.append(f"- `{d.full}` (`spec/lean/{d.file}:{d.line}`) — {flatten(d.doc)}")
    else:
        out.append("None.")
    out.append("")
    out.append("## Hypotheses that act like axioms")
    out.append("")
    out.append(
        "Theorems that take, as a hypothesis, a property of the signature abstraction that `verify_sound` does not "
        "give (the keys' signatures being disjoint: `sep`). A reviewer decides whether it becomes an axiom in "
        "`Canon.lean` or stays a hypothesis of these theorems."
    )
    out.append("")
    for d in seps:
        m = re.search(r"\(sep\s*:[^)]*\)", d.signature)
        out.append(f"- `{d.full}` — `{m.group(0) if m else 'sep'}`")
    if not seps:
        out.append("None.")
    out.append("")
    out.append("## Lean ↔ Python divergences (from the code comments)")
    out.append("")
    out.append(
        "Every sentence of the Lean sources' comments that mentions Python, and the golden tests' notes on the "
        "stand-ins; the agents' reports add their own list below."
    )
    out.append("")
    out.extend(divergences(files))
    out.append("")
    if EXTRA.exists():
        out.append("## Lean ↔ Python divergences (from the agents' reports)")
        out.append("")
        out.append(f"_Appended verbatim from `{EXTRA.relative_to(ROOT)}`._")
        out.append("")
        out.append(EXTRA.read_text(encoding="utf-8").rstrip())
        out.append("")
    # per file
    for f in files:
        out.append(f"# `spec/lean/{f.path}`")
        out.append("")
        if f.header:
            out.append(f.header)
            out.append("")
        defs = [d for d in f.decls if d.kind != "theorem"]
        th = [d for d in f.decls if d.kind == "theorem"]
        mains = [d for d in th if is_main[id(d)]]
        helpers = [d for d in th if not is_main[id(d)]]
        out.append("## Definitions")
        out.append("")
        for group, ds in by_group(defs):
            if group:
                out.append(f"### {group}")
                out.append("")
            for d in ds:
                out.extend(render_definition(d))
        out.append("## Theorems")
        out.append("")
        if not mains:
            out.append("None named by the index.")
            out.append("")
        for group, ds in by_group(mains):
            if group:
                out.append(f"### {group}")
                out.append("")
            for d in ds:
                out.extend(render_theorem(d, heading=True))
        out.append("## Helper lemmas")
        out.append("")
        if not helpers:
            out.append("None.")
            out.append("")
        for d in helpers:
            out.extend(render_theorem(d, heading=False))
    out.append("# Golden exporters (not part of the model)")
    out.append("")
    out.append(
        "The files that compute the golden sets from the definitions above (`lake exe golden <dir>`): "
        + ", ".join(f"`spec/lean/{e}`" for e in EXPORTER_FILES)
        + "."
    )
    out.append("")
    return "\n".join(out).rstrip() + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--axioms", type=Path, help="a saved output of `lake env lean --run scripts/Axioms.lean`")
    ap.add_argument("--no-axioms", action="store_true", help="do not run lake; axioms are left unknown")
    ap.add_argument("-o", "--out", type=Path, help="write here instead of stdout")
    a = ap.parse_args()
    files = [parse_file(rel) for rel in MODEL_FILES]
    per: dict[str, list[str]] = {}
    declared: list[str] = []
    have = not a.no_axioms
    if have:
        text = a.axioms.read_text(encoding="utf-8") if a.axioms else run_axioms()
        per, declared = parse_axioms(text)
    known: set[str] = set()
    for f in files:
        for d in f.decls:
            if d.kind == "theorem":
                known.add(d.full)
                if have:
                    d.axioms = per.get(d.full, None)
                    if d.axioms is None:
                        sys.stderr.write(f"warning: no axioms line for {d.full}\n")
    generated = sorted(n for n in per if n not in known)
    text = render(files, declared, generated, have)
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
