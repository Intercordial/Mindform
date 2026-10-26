/** Presentation data for known characters (names, accent colours, model files). */
export interface CharacterStyle {
  id: string;
  name: string;
  /** Accent colour for tags, bubbles and transcript names. */
  color: string;
  /** Hair tint used when the shared placeholder model stands in. */
  hair: string;
}

export const CHARACTERS: Record<string, CharacterStyle> = {
  sora: { id: 'sora', name: '天野空', color: '#39c5bb', hair: '#4fd1c5' },
  yui: { id: 'yui', name: '白石结衣', color: '#f2c94c', hair: '#f7d774' },
  nana: { id: 'nana', name: '水濑奈奈', color: '#f09ab4', hair: '#f6a9c1' },
};

const FALLBACK_COLORS = ['#8fb8d8', '#b48fcb', '#7dbe9e', '#e9a46c'];

export function characterStyle(id: string, name?: string): CharacterStyle {
  const known = Object.hasOwn(CHARACTERS, id) ? CHARACTERS[id] : undefined;
  if (known) return { ...known, name: name || known.name };
  let h = 0;
  for (const ch of id) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  const color = FALLBACK_COLORS[h % FALLBACK_COLORS.length];
  return { id, name: name || id, color, hair: color };
}

/**
 * A character named by an avatar (`char/sora` -> `sora`), or null. Avatars are
 * resolved by each renderer locally ([X-31]): `char/<name>` is
 * `models/<name>.vrm` when the server lists it, else the placeholder. Any
 * presence may declare any avatar, so this only picks a look, never an
 * identity (the pet finds its character by `mine` and name).
 */
export function avatarCharacter(avatar: string | null | undefined): string | null {
  const m = avatar ? /^char\/([a-z0-9_]{1,40})$/.exec(avatar) : null;
  return m ? m[1] : null;
}

/** Models live under /models (assets/models in the repo, gitignored). */
export const PLACEHOLDER_MODEL = 'models/placeholder.vrm';

/** Candidate URLs for an agent's model: explicit URL or id, then the placeholder. */
export function modelUrls(id: string, model?: string): string[] {
  let primary: string;
  if (model && (model.includes('/') || model.endsWith('.vrm'))) primary = model;
  else primary = `models/${model || id}.vrm`;
  return primary === PLACEHOLDER_MODEL ? [primary] : [primary, PLACEHOLDER_MODEL];
}

let manifest: Promise<Set<string> | null> | null = null;

/** Model files the server says exist (null when it can't tell, e.g. a static host). */
function availableModels(): Promise<Set<string> | null> {
  manifest ??= fetch('models/index.json', { cache: 'no-cache' })
    .then(async (r) => {
      if (!r.ok || !(r.headers.get('content-type') ?? '').includes('json')) return null;
      const data = (await r.json()) as { models?: unknown };
      return Array.isArray(data.models) ? new Set(data.models.map(String)) : null;
    })
    .catch(() => null);
  return manifest;
}

/** Like modelUrls, but skips files the server reports as missing. */
export async function resolveModelUrls(id: string, model?: string): Promise<string[]> {
  const urls = modelUrls(id, model);
  const have = await availableModels();
  if (!have) return urls;
  const kept = urls.filter((u) => !u.startsWith('models/') || have.has(u.slice('models/'.length)));
  return kept.length ? kept : urls;
}
