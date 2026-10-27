// What-if scenarios: edits to a plan (toggle an instance, add an instance of a functor, remove one, set or
// clear an explicit bind, change an instance's functor), applied to the base plan and re-run through the
// engine. The scenario is data; the left panel edits it and shows its diff against the base.
import { analyze, diffPlans, type Analysis, type Binds, type Catalog, type Plan, type PlanDiff, type PlanSet } from './engine.ts';
import type { MindReport } from './report.ts';

export interface Scenario {
  /** instances switched off (members of the base plan) or on (absent ones) */
  toggled: Record<string, boolean>;
  added: Record<string, string>; // new instance name -> functor id
  removed: string[];
  binds: Record<string, string | null>; // "inst.iface" -> provider, null = cleared
  functors: Record<string, string>; // instance -> replacement functor
}

export const emptyScenario = (): Scenario => ({ toggled: {}, added: {}, removed: [], binds: {}, functors: {} });

export function isEmpty(sc: Scenario): boolean {
  return !Object.keys(sc.toggled).length && !Object.keys(sc.added).length && !sc.removed.length && !Object.keys(sc.binds).length && !Object.keys(sc.functors).length;
}

/** The base plan of a mind: the members of its composition (absent ones are off until toggled). */
export function basePlan(m: MindReport, catalog: Catalog): PlanSet {
  const instances: Plan = {};
  const present = new Set(m.instances.map((i) => i.name));
  for (const [name, fid] of Object.entries(m.plan)) if (present.has(name)) instances[name] = fid;
  void catalog;
  return { instances, binds: { ...m.binds } };
}

/** The planned instances that are not members (functor from the plan, else the catalog entry of the same name). */
export function absentPlan(m: MindReport, catalog: Catalog): Plan {
  const ids = new Set([...(Symbol.iterator in Object(catalog) ? [...(catalog as Iterable<{ id: string }>)] : Object.values(catalog))].map((f) => f.id));
  const present = new Set(m.instances.map((i) => i.name));
  const out: Plan = {};
  for (const [name, fid] of Object.entries(m.plan)) if (!present.has(name)) out[name] = fid;
  for (const name of m.absent) if (!(name in out) && !present.has(name)) out[name] = ids.has(name) ? name : '';
  return out;
}

export function applyScenario(base: PlanSet, absent: Plan, sc: Scenario): PlanSet {
  const instances: Plan = { ...base.instances };
  for (const [name, on] of Object.entries(sc.toggled)) {
    if (on && absent[name]) instances[name] = absent[name];
    else if (!on) delete instances[name];
  }
  for (const [name, fid] of Object.entries(sc.added)) instances[name] = fid;
  for (const name of sc.removed) delete instances[name];
  for (const [name, fid] of Object.entries(sc.functors)) if (name in instances) instances[name] = fid;
  const binds: Binds = { ...base.binds };
  for (const [key, v] of Object.entries(sc.binds)) {
    if (v === null) delete binds[key];
    else binds[key] = v;
  }
  return { instances, binds };
}

export interface ScenarioResult {
  plan: PlanSet;
  analysis: Analysis;
  diff: PlanDiff;
}

export function runScenario(catalog: Catalog, base: PlanSet, absent: Plan, sc: Scenario): ScenarioResult {
  const plan = applyScenario(base, absent, sc);
  return { plan, analysis: analyze(catalog, plan.instances, plan.binds), diff: diffPlans(catalog, base, plan) };
}
