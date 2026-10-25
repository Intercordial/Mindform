import * as THREE from 'three';

/** Three-band toon ramp so furniture shades like the MToon characters. */
let ramp: THREE.DataTexture | null = null;
function toonRamp(): THREE.DataTexture {
  if (ramp) return ramp;
  const levels = [90, 170, 225, 255];
  const data = new Uint8Array(levels.length * 4);
  levels.forEach((v, i) => data.set([v, v, v, 255], i * 4));
  ramp = new THREE.DataTexture(data, levels.length, 1, THREE.RGBAFormat);
  ramp.minFilter = THREE.NearestFilter;
  ramp.magFilter = THREE.NearestFilter;
  ramp.generateMipmaps = false;
  ramp.needsUpdate = true;
  return ramp;
}

const cache = new Map<string, THREE.MeshToonMaterial>();

export function toon(color: THREE.ColorRepresentation, opts: { map?: THREE.Texture; emissive?: THREE.ColorRepresentation; key?: string } = {}): THREE.MeshToonMaterial {
  const key = opts.key ?? `${new THREE.Color(color).getHexString()}|${opts.map?.uuid ?? ''}|${opts.emissive ?? ''}`;
  let m = cache.get(key);
  if (!m) {
    m = new THREE.MeshToonMaterial({ color, gradientMap: toonRamp(), map: opts.map ?? null });
    if (opts.emissive !== undefined) m.emissive = new THREE.Color(opts.emissive);
    m.name = key;
    // plain colour: static meshes using it can be merged into one vertex-coloured draw call
    m.userData.flat = !opts.map && opts.emissive === undefined;
    cache.set(key, m);
  }
  return m;
}

/** Shared material for merged flat-colour meshes (colour comes from vertex colours). */
let flatMat: THREE.MeshToonMaterial | null = null;
export function flatToon(): THREE.MeshToonMaterial {
  flatMat ??= new THREE.MeshToonMaterial({ color: '#ffffff', vertexColors: true, gradientMap: toonRamp() });
  return flatMat;
}

export { toonRamp };

/** Room palette: oak, mint walls, dusty blue sofa, character-colour accents. */
export const PALETTE = {
  floor: '#c99a6c',
  slab: '#8a6650',
  wallUpper: '#dcebe3',
  wallLower: '#f4efe7',
  wallTop: '#f1ebe2',
  trim: '#f8f4ee',
  rail: '#b7865c',
  oak: '#d8b48a',
  oakDark: '#a97a55',
  white: '#f5f2ed',
  charcoal: '#30313b',
  steel: '#7c808c',
  navy: '#56637f',
  sofa: '#93a6c4',
  sofaDeep: '#7d90b0',
  knit: '#f2e7d4',
  rug: '#f1d6cf',
  rugRing: '#e3aca6',
  leaf: '#6fae6a',
  leafDark: '#4d8b58',
  terracotta: '#c97b5d',
  ceramic: '#f3f1ec',
  brass: '#c9a86b',
  lampShade: '#f8e9cb',
  curtain: '#f3cfc0',
  sora: '#39c5bb',
  yui: '#f2c94c',
  nana: '#f09ab4',
} as const;

export const BOOK_COLORS = ['#d96c6c', '#e9b44c', '#6c9ac4', '#7dbe9e', '#b48fcb', '#f2eee6', '#3e4a61', '#e58faa', '#8fb8d8', '#c9a27e'];
