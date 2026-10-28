// The report as the tool sees it: v2 (docs/design/M11.md §1.1: shared catalog, packages, services, several
// minds with plans and the design history) and v1 (one mind, top-level composition; also a `{minds: {...}}` map
// of v1 reports as the house served it) are both accepted and normalized to `Report`. A mind's design is its
// `definition` (R2: the stage in effect) with `definitions` as the version history; a report written before R2
// (`genome` / `genomes`, pasted from a file) is read the same way. Nothing here touches the DOM; every string
// stays data until the views put it into text nodes.
import { type Binds, type FunctorType, type Iface, type Plan, type Req } from './engine.ts';

export interface FunctorEntry extends FunctorType {
  cls: string;
  config: string[];
  origin: string;
  package: string | null;
}

export interface Tunable {
  env: string;
  name: string;
  default: number;
  minimum: number;
  maximum: number;
  description: string;
}

export interface ActionSig {
  name: string;
  description: string;
  params: Record<string, unknown>;
  confirm: boolean;
}

export interface StreamSig {
  name: string;
  description: string;
  modality: string;
  overflow: string;
  wake: boolean;
  interactive: boolean;
}

export interface Instance {
  name: string;
  kind: string;
  version: number;
  functor: string | null;
  cls: string;
  provides: Iface[];
  requires: Req[];
  tunables: Tunable[];
  actions: ActionSig[];
  streams: StreamSig[];
  instructions: string | null;
}

export interface Binding {
  instance: string;
  interface: string;
  to: string | string[] | null;
}

export interface Definition {
  version: number;
  codec: string;
  source: string; // the canonical program of the stage in effect ('' in a report written before R2)
  pending: number | null; // a version committed, in effect from the next wake boundary
  tunables: Record<string, number>; // `instance.parameter` the program sets
  reason: string;
}

export interface DefinitionVersion {
  version: number;
  reason: string;
  plan: Plan; // empty when the version no longer evaluates (then `error` says why)
  binds: Binds;
  error: string | null;
}

export interface MindReport {
  name: string;
  instances: Instance[];
  bindings: Binding[];
  order: string[];
  absent: string[];
  services: string[];
  plan: Plan; // every planned instance (the absent ones included), as the configuration + definition plan it
  binds: Binds;
  definition: Definition;
  definitions: DefinitionVersion[];
  source: 'home' | 'house' | null; // the site: the minds directory or a running house (null elsewhere)
}

export interface Package {
  id: string;
  version: string;
  kind: string;
  entry: string;
  description: string;
  author: string;
  licence: string;
  capabilities: string[];
  allowed: string[];
  origin: string;
  host: Record<string, unknown>;
  status: string;
}

/** Where the site's report comes from (served by `mindform modules serve`; absent in a report from the CLI). */
export interface Sources {
  home: { minds_dir: string; ok: boolean } | null;
  house: { url: string; ok: boolean; error: string | null } | null;
}

export interface Report {
  schema: number;
  catalog: FunctorEntry[];
  packages: Package[];
  services: string[];
  minds: Record<string, MindReport>;
  seq: number | null; // the site's change counter (null when the report did not come from the site)
  sources: Sources | null;
}

type J = Record<string, unknown>;
const obj = (v: unknown): J => (v && typeof v === 'object' && !Array.isArray(v) ? (v as J) : {});
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const str = (v: unknown, d = ''): string => (typeof v === 'string' ? v : v == null ? d : String(v));
const num = (v: unknown, d = 0): number => (typeof v === 'number' && Number.isFinite(v) ? v : d);
const strs = (v: unknown): string[] => arr(v).map((x) => str(x));

function iface(v: unknown): Iface {
  const o = obj(v);
  return { name: str(o.name), version: num(o.version, 1), protocol: o.protocol == null ? null : str(o.protocol) };
}

function req(v: unknown): Req {
  const o = obj(v);
  return { name: str(o.name), version: num(o.version, 1), optional: Boolean(o.optional), many: Boolean(o.many) };
}

function functor(v: unknown): FunctorEntry {
  const o = obj(v);
  return {
    id: str(o.id),
    kind: str(o.kind, 'module'),
    cls: str(o.cls),
    requires: arr(o.requires).map(req),
    provides: arr(o.provides).map(iface),
    config: strs(o.config),
    origin: str(o.origin, 'builtin'),
    package: o.package == null ? null : str(o.package),
  };
}

function instance(v: unknown): Instance {
  const o = obj(v);
  return {
    name: str(o.name),
    kind: str(o.kind, 'module'),
    version: num(o.version, 1),
    functor: o.functor == null ? null : str(o.functor),
    cls: str(o.cls),
    provides: arr(o.provides).map(iface),
    requires: arr(o.requires).map(req),
    tunables: arr(o.tunables).map((t) => {
      const x = obj(t);
      return { env: str(x.env), name: str(x.name), default: num(x.default), minimum: num(x.minimum), maximum: num(x.maximum), description: str(x.description) };
    }),
    actions: arr(o.actions).map((a) => {
      const x = obj(a);
      return { name: str(x.name), description: str(x.description), params: obj(x.params), confirm: Boolean(x.confirm) };
    }),
    streams: arr(o.streams).map((s) => {
      const x = obj(s);
      return { name: str(x.name), description: str(x.description), modality: str(x.modality), overflow: str(x.overflow), wake: Boolean(x.wake), interactive: Boolean(x.interactive) };
    }),
    instructions: typeof o.instructions === 'string' ? o.instructions : null,
  };
}

function definition(v: unknown): Definition {
  const o = obj(v);
  const tun: Record<string, number> = {};
  for (const [k, x] of Object.entries(obj(o.tunables))) tun[k] = num(x);
  const pending = typeof o.pending === 'number' && Number.isFinite(o.pending) ? o.pending : null;
  return { version: num(o.version), codec: str(o.codec, 'meta'), source: str(o.source), pending, tunables: tun, reason: str(o.reason) };
}

function planOf(v: unknown): Plan {
  const out: Plan = {};
  for (const [k, x] of Object.entries(obj(v))) out[k] = str(x);
  return out;
}

function bindsOf(v: unknown): Binds {
  const out: Binds = {};
  if (Array.isArray(v)) {
    for (const b of v) {
      const o = obj(b);
      out[`${str(o.instance)}.${str(o.interface)}`] = str(o.to ?? o.provider);
    }
    return out;
  }
  for (const [k, x] of Object.entries(obj(v))) out[k] = str(x);
  return out;
}

function pkg(v: unknown): Package {
  const o = obj(v);
  return {
    id: str(o.id),
    version: str(o.version),
    kind: str(o.kind),
    entry: str(o.entry),
    description: str(o.description),
    author: str(o.author),
    licence: str(o.licence ?? o.license),
    capabilities: strs(o.capabilities),
    allowed: strs(o.allowed),
    origin: str(o.origin),
    host: obj(o.host),
    status: str(o.status ?? o.loaded ?? ''),
  };
}

function mind(name: string, v: unknown): MindReport | null {
  const o = obj(v);
  const comp = obj(o.composition);
  if (!Array.isArray(comp.instances)) return null;
  const instances = arr(comp.instances).map(instance);
  const bindings: Binding[] = arr(comp.bindings).map((b) => {
    const x = obj(b);
    const to = x.to;
    return { instance: str(x.instance), interface: str(x.interface), to: to == null ? null : Array.isArray(to) ? strs(to) : str(to) };
  });
  const absent = strs(comp.absent);
  const planned = obj(o.plan);
  let plan = planOf(planned.instances);
  if (!Object.keys(plan).length) {
    // v1: the plan is the composition's instances (an absent one has no functor in the report)
    for (const i of instances) if (i.functor) plan[i.name] = i.functor;
  }
  // the composition is the authority on what is a member: an instance it holds is in the plan
  for (const i of instances) if (!(i.name in plan)) plan = { ...plan, [i.name]: i.functor ?? i.cls };
  const definitions: DefinitionVersion[] = arr(o.definitions ?? o.genomes).map((g) => {
    const x = obj(g);
    const p = obj(x.plan);
    return {
      version: num(x.version),
      reason: str(x.reason),
      plan: planOf('instances' in p ? p.instances : x.plan),
      binds: bindsOf(x.binds ?? p.binds),
      error: typeof x.error === 'string' && x.error ? x.error : null,
    };
  });
  return {
    name,
    instances,
    bindings,
    order: strs(comp.order).length ? strs(comp.order) : instances.map((i) => i.name),
    absent,
    services: strs(comp.services),
    plan,
    binds: bindsOf(planned.binds),
    definition: definition(o.definition ?? o.genome),
    definitions: definitions.sort((a, b) => a.version - b.version),
    source: o.source === 'home' || o.source === 'house' ? o.source : null,
  };
}

/** Parse a report of either schema. Throws with a readable message on anything else. */
export function parseReport(json: unknown): Report {
  const root = obj(json);
  const mindsRaw: Record<string, unknown> = root.minds && typeof root.minds === 'object' ? (root.minds as Record<string, unknown>) : root.composition ? { [str(root.mind, 'mind')]: root } : {};
  const names = Object.keys(mindsRaw).sort();
  if (!names.length) throw new Error('not a modules report: no composition and no minds');
  let catalog = arr(root.catalog).map(functor);
  const minds: Record<string, MindReport> = {};
  for (const n of names) {
    const m = mind(n, mindsRaw[n]);
    if (!m) throw new Error(`not a modules report: mind ${JSON.stringify(n)} has no composition`);
    minds[n] = m;
    if (!catalog.length) catalog = arr(obj(mindsRaw[n]).catalog).map(functor); // v1: the catalog per mind
  }
  // an instance whose functor the catalog does not know (v1 without a plan, a removed package) is typed by its
  // own signature so the engine can still resolve the plan
  const known = new Set(catalog.map((f) => f.id));
  for (const m of Object.values(minds)) {
    for (const i of m.instances) {
      const fid = m.plan[i.name];
      if (fid && !known.has(fid)) {
        known.add(fid);
        catalog.push({ id: fid, kind: i.kind, cls: i.cls, requires: i.requires, provides: i.provides, config: [], origin: 'instance', package: null });
      }
    }
  }
  catalog.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const services = root.services ? strs(root.services) : [...new Set(Object.values(minds).flatMap((m) => m.services))].sort();
  return { schema: num(root.schema, 1), catalog, packages: arr(root.packages).map(pkg), services, minds, seq: typeof root.seq === 'number' && Number.isFinite(root.seq) ? root.seq : null, sources: sources(root.sources) };
}

function sources(v: unknown): Sources | null {
  if (!v || typeof v !== 'object') return null;
  const o = obj(v);
  const home = o.home && typeof o.home === 'object' ? { minds_dir: str(obj(o.home).minds_dir), ok: Boolean(obj(o.home).ok) } : null;
  const house = o.house && typeof o.house === 'object' ? { url: str(obj(o.house).url), ok: Boolean(obj(o.house).ok), error: obj(o.house).error == null ? null : str(obj(o.house).error) } : null;
  return { home, house };
}

export function instanceOf(m: MindReport, name: string): Instance | undefined {
  return m.instances.find((i) => i.name === name);
}
