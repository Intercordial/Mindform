// Visual tokens (docs/design/M11.md §1.4, after VisualProof): a quiet light canvas and translucent surfaces,
// one gradient reserved for the title and what is selected, edges from the user (orange) to the used (blue).
// The board paints with these values as attributes (not CSS variables) so an exported SVG looks the same
// outside the page; the panels use the same values through CSS variables in styles.css.

export type ThemeName = 'light' | 'dark' | 'system';

export interface Palette {
  canvas: string;
  surface: string;
  surfaceSolid: string;
  line: string;
  ink: string;
  muted: string;
  faint: string;
  accent: string;
  gradient: [string, string, string];
  edgeFrom: string; // the user (requirer)
  edgeTo: string; // the used (provider)
  unmet: string;
  kinds: Record<string, string>;
  diff: { added: string; removed: string; replaced: string; rebound: string };
}

export const LIGHT: Palette = {
  canvas: '#f5f5f7',
  surface: 'rgba(255,255,255,.78)',
  surfaceSolid: '#ffffff',
  line: 'rgba(0,0,0,.12)',
  ink: '#1d1d1f',
  muted: '#5f5f64',
  faint: '#707075',
  accent: '#7655e9',
  gradient: ['#5e5ce6', '#bf5af2', '#ff375f'],
  edgeFrom: 'rgba(240,110,20,.85)',
  edgeTo: 'rgba(59,91,219,.85)',
  unmet: '#e5484d',
  kinds: {
    kernel: '#c2410c',
    organizer: '#b45309',
    codec: '#7c6f00',
    llm: '#15803d',
    router: '#0e7490',
    harness: '#6d28d9',
    env: '#2f5fd1',
    interaction: '#b0388a',
    service: '#8a7f00',
    interface: '#5f5f64',
    module: '#5f5f64',
  },
  diff: { added: '#15803d', removed: '#e5484d', replaced: '#b45309', rebound: '#2f5fd1' },
};

export const DARK: Palette = {
  canvas: '#141416',
  surface: 'rgba(30,30,34,.78)',
  surfaceSolid: '#1e1e22',
  line: 'rgba(255,255,255,.14)',
  ink: '#f2f2f4',
  muted: '#a1a1a8',
  faint: '#8a8a92',
  accent: '#9b85f0',
  gradient: ['#7d7bff', '#d07cff', '#ff6482'],
  edgeFrom: 'rgba(255,140,60,.9)',
  edgeTo: 'rgba(110,140,255,.9)',
  unmet: '#ff6b70',
  kinds: {
    kernel: '#ff8a6c',
    organizer: '#f0a35c',
    codec: '#e0cd4a',
    llm: '#5fd38c',
    router: '#4fd0e3',
    harness: '#b39bff',
    env: '#7aa2ff',
    interaction: '#ff85d0',
    service: '#d6c94a',
    interface: '#a1a1a8',
    module: '#a1a1a8',
  },
  diff: { added: '#5fd38c', removed: '#ff6b70', replaced: '#f0a35c', rebound: '#7aa2ff' },
};

export const KIND_ORDER = ['kernel', 'organizer', 'codec', 'llm', 'router', 'harness', 'env', 'interaction', 'service'];

export function kindColor(p: Palette, kind: string): string {
  return p.kinds[kind] ?? p.kinds.module;
}

/** Which palette the document shows now (the `data-theme` attribute, else the system preference). */
export function currentPalette(): Palette {
  const forced = document.documentElement.dataset.theme;
  const dark = forced === 'dark' || (forced !== 'light' && window.matchMedia('(prefers-color-scheme: dark)').matches);
  return dark ? DARK : LIGHT;
}

export function applyTheme(name: ThemeName): void {
  if (name === 'system') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = name;
  try {
    localStorage.setItem('mindform.modules.theme', name);
  } catch {
    /* storage may be unavailable */
  }
}

export function storedTheme(): ThemeName {
  try {
    const t = localStorage.getItem('mindform.modules.theme');
    if (t === 'light' || t === 'dark') return t;
  } catch {
    /* storage may be unavailable */
  }
  return 'system';
}

export const reducedMotion = (): boolean => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
