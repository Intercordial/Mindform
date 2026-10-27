// The page's state and the actions the chrome calls on it (main.ts implements them).
import type { Report } from './report.ts';
import type { Scenario } from './scenario.ts';
import type { ThemeName } from './theme.ts';

export type View = 'instances' | 'types' | 'packages' | 'diff';
export type Mode = 'selection' | 'rests' | 'used';
export type Sheet = 'none' | 'left' | 'right';

export const VIEWS: { id: View; label: string }[] = [
  { id: 'instances', label: 'Instances' },
  { id: 'types', label: 'Types' },
  { id: 'packages', label: 'Packages' },
  { id: 'diff', label: 'Diff' },
];

export const MODES: { id: Mode; label: string; title: string }[] = [
  { id: 'selection', label: 'Selection', title: 'light the selected instances and their direct edges' },
  { id: 'rests', label: 'Rests on', title: 'light everything the selection depends on, transitively' },
  { id: 'used', label: 'Used by', title: 'light everything that depends on the selection, transitively' },
];

export interface AppState {
  report: Report | null;
  source: string;
  mind: string | null;
  view: View;
  mode: Mode;
  selected: string[];
  hover: string | null;
  scenarios: Record<string, Scenario | undefined>;
  showEdges: boolean;
  theme: ThemeName;
  diffA: string | null;
  diffB: string | null;
  sheet: Sheet;
  legendOpen: boolean;
  error: string | null;
}

export interface Actions {
  setView(v: View): void;
  setMode(m: Mode): void;
  setMind(name: string): void;
  select(id: string, additive: boolean): void;
  deselect(id: string): void;
  clearSelection(): void;
  hover(id: string | null): void;
  loadUrl(url: string): void;
  loadFile(file: File): void;
  loadText(text: string, label: string): void;
  zoom(f: number): void;
  fit(): void;
  setTheme(t: ThemeName): void;
  toggleEdges(): void;
  exportSvg(): void;
  exportPng(): void;
  showSvgText(): void;
  setSheet(s: Sheet): void;
  toggleLegend(): void;
  editScenario(mind: string, fn: (sc: Scenario) => void): void;
  resetScenario(mind: string): void;
  setDiff(a: string | null, b: string | null): void;
}
