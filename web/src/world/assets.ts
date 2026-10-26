import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import type { AssetFile, AssetRef, PlotId } from '../protocol';

/**
 * Asset packages ([X-30][X-31], design §4.4): an element may name a glb in a
 * package of its plot to replace its kind's look. The house's Gateway serves
 * them at `/assets/<i,j>/<package>/<path>` after its own checks (denylist,
 * limits); this loader checks again what it can: the file must be listed in
 * the plot's manifest, within the size limits (per file, and per plot over
 * everything loaded for it), the glb magic, the SHA-256 from the manifest
 * (where the page has WebCrypto), and that the model fetches nothing: every
 * URL inside it except its own embedded data is refused. Models never carry
 * code; GLTFLoader runs none.
 */

/** design §3.2 genesis params: asset_file_bytes, asset_plot_bytes. */
export const ASSET_FILE_BYTES = 16 * 1024 * 1024;
export const ASSET_PLOT_BYTES = 128 * 1024 * 1024;
const FETCH_TIMEOUT_MS = 20_000;

const plotKeyOf = (plot: PlotId) => `${plot[0]},${plot[1]}`;

export class AssetLoader {
  /** Parsed models by URL (each use gets a clone sharing geometry and materials), per plot. */
  private readonly cache = new Map<string, Map<string, Promise<THREE.Object3D | null>>>();
  /** Bytes reserved per plot (by the manifests' sizes, before fetching). */
  private readonly bytes = new Map<string, number>();
  private readonly loader: GLTFLoader;

  /** `resolve`: absolute URL for a same-origin path such as "assets/0,0/<package>/<path>". */
  constructor(private readonly resolve: (path: string) => string) {
    const manager = new THREE.LoadingManager();
    // only the model's own embedded buffers and images (blob:/data:) may load; nothing from the network
    manager.setURLModifier((url) => (/^(blob|data):/.test(url) ? url : 'data:,'));
    this.loader = new GLTFLoader(manager);
  }

  /** The model of `ref` (the manifest's `file`) in plot `plot`, or null when it may not or cannot be shown. */
  load(plot: PlotId, ref: AssetRef, file: AssetFile): Promise<THREE.Object3D | null> {
    const key = plotKeyOf(plot);
    const url = this.resolve(`assets/${key}/${ref.package}/${ref.path}`);
    let models = this.cache.get(key);
    if (!models) this.cache.set(key, (models = new Map()));
    let p = models.get(url);
    if (!p) {
      p = this.fetchModel(key, url, file);
      models.set(url, p);
      const mine = models;
      p.catch(() => mine.delete(url));
    }
    return p.then((obj) => (obj ? obj.clone(true) : null));
  }

  /** A plot left the window: forget its models and its byte count. */
  release(plot: PlotId): void {
    const key = plotKeyOf(plot);
    this.cache.delete(key);
    this.bytes.delete(key);
  }

  private async fetchModel(plotKey: string, url: string, file: AssetFile): Promise<THREE.Object3D | null> {
    if (file.type !== 'model/gltf-binary' || file.size > ASSET_FILE_BYTES) return null;
    // reserve the declared size now: loads of one plot run concurrently
    const used = this.bytes.get(plotKey) ?? 0;
    if (used + file.size > ASSET_PLOT_BYTES) return null;
    this.bytes.set(plotKey, used + file.size);
    const abort = new AbortController();
    const timer = window.setTimeout(() => abort.abort(new Error('timeout')), FETCH_TIMEOUT_MS);
    let data: ArrayBuffer;
    try {
      const r = await fetch(url, { credentials: 'same-origin', signal: abort.signal, cache: 'force-cache' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const declared = Number(r.headers.get('content-length') ?? NaN);
      if (declared > file.size) throw new Error('larger than the manifest says');
      data = await r.arrayBuffer();
    } finally {
      window.clearTimeout(timer);
    }
    if (data.byteLength !== file.size) throw new Error('size does not match the manifest');
    const magic = new Uint8Array(data, 0, Math.min(4, data.byteLength));
    if (String.fromCharCode(...magic) !== 'glTF') throw new Error('not a glb');
    if (crypto.subtle) {
      const hash = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', data)), (b) => b.toString(16).padStart(2, '0')).join('');
      if (hash !== file.sha256) throw new Error('sha256 does not match the manifest');
    }
    const gltf = await this.loader.parseAsync(data, '');
    const root = gltf.scene;
    root.traverse((o) => {
      const m = o as THREE.Mesh;
      if (m.isMesh) m.castShadow = m.receiveShadow = true;
    });
    return root;
  }
}
