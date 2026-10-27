// Diff: pick two plans — two minds, two genome versions of one mind, or a mind's base vs its scenario — and
// compare them with the engine (added / removed / replaced / rebound).
import { type Catalog, type PlanSet } from './engine.ts';
import type { MindReport, Report } from './report.ts';
import { absentPlan, applyScenario, basePlan, type Scenario } from './scenario.ts';

export type PlanRef = { kind: 'mind'; mind: string } | { kind: 'genome'; mind: string; version: number } | { kind: 'scenario'; mind: string };

export interface PlanChoice {
  key: string;
  label: string;
  ref: PlanRef;
}

export function refKey(r: PlanRef): string {
  return r.kind === 'genome' ? `genome:${r.mind}:${r.version}` : `${r.kind}:${r.mind}`;
}

export function parseRef(key: string): PlanRef | null {
  const [kind, mind, v] = key.split(':');
  if (kind === 'mind' && mind) return { kind, mind };
  if (kind === 'scenario' && mind) return { kind, mind };
  if (kind === 'genome' && mind && v !== undefined && Number.isFinite(Number(v))) return { kind, mind, version: Number(v) };
  return null;
}

/** Every plan one can pick, in a stable order: each mind, its genome versions, its scenario (when edited). */
export function choices(report: Report, scenarios: Record<string, Scenario | undefined>, hasEdits: (sc: Scenario | undefined) => boolean): PlanChoice[] {
  const out: PlanChoice[] = [];
  for (const name of Object.keys(report.minds).sort()) {
    const m = report.minds[name];
    out.push({ key: refKey({ kind: 'mind', mind: name }), label: `${name} (now, genome v${m.genome.version})`, ref: { kind: 'mind', mind: name } });
    for (const g of m.genomes) {
      if (g.version === m.genome.version && Object.keys(g.plan).length === 0) continue;
      out.push({ key: refKey({ kind: 'genome', mind: name, version: g.version }), label: `${name} genome v${g.version}${g.reason ? ` — ${g.reason}` : ''}`, ref: { kind: 'genome', mind: name, version: g.version } });
    }
    if (hasEdits(scenarios[name])) out.push({ key: refKey({ kind: 'scenario', mind: name }), label: `${name} scenario`, ref: { kind: 'scenario', mind: name } });
  }
  return out;
}

export function planOf(report: Report, ref: PlanRef, scenarios: Record<string, Scenario | undefined>, catalog: Catalog): PlanSet | null {
  const m: MindReport | undefined = report.minds[ref.mind];
  if (!m) return null;
  if (ref.kind === 'mind') return basePlan(m, catalog);
  if (ref.kind === 'scenario') {
    const sc = scenarios[ref.mind];
    return sc ? applyScenario(basePlan(m, catalog), absentPlan(m, catalog), sc) : basePlan(m, catalog);
  }
  const g = m.genomes.find((x) => x.version === ref.version);
  if (!g) return null;
  // a genome version's static plan names every planned instance; the ones absent now stay out of the picture
  // only when the version is the current one (then the live composition is the authority)
  if (g.version === m.genome.version && Object.keys(g.plan).length === 0) return basePlan(m, catalog);
  return { instances: { ...g.plan }, binds: { ...g.binds } };
}

export function refLabel(ref: PlanRef, report: Report): string {
  if (ref.kind === 'mind') return `${ref.mind} v${report.minds[ref.mind]?.genome.version ?? '?'}`;
  if (ref.kind === 'genome') return `${ref.mind} v${ref.version}`;
  return `${ref.mind} scenario`;
}
