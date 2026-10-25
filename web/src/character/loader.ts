import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils, type VRM } from '@pixiv/three-vrm';

const bufferCache = new Map<string, Promise<ArrayBuffer>>();

async function fetchBuffer(url: string): Promise<ArrayBuffer> {
  let p = bufferCache.get(url);
  if (!p) {
    p = fetch(url).then(async (res) => {
      if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
      const type = res.headers.get('content-type') ?? '';
      // Dev servers with SPA fallback answer unknown paths with index.html.
      if (type.includes('text/html')) throw new Error(`${url}: not a model file`);
      return res.arrayBuffer();
    });
    bufferCache.set(url, p);
    p.catch(() => bufferCache.delete(url));
  }
  return p;
}

export interface LoadedVRM {
  vrm: VRM;
  /** The URL that actually loaded (may be a fallback). */
  url: string;
  isFallback: boolean;
}

/**
 * Load a VRM, trying each URL in order (e.g. the character's real model, then
 * the shared placeholder). The same file can be loaded several times; the
 * download is shared and each call gets an independent scene graph.
 */
export async function loadVRM(urls: string[]): Promise<LoadedVRM> {
  const errors: string[] = [];
  for (let i = 0; i < urls.length; i++) {
    const url = urls[i];
    let buf: ArrayBuffer;
    try {
      buf = await fetchBuffer(url);
    } catch (err) {
      errors.push(String(err));
      continue;
    }
    const loader = new GLTFLoader();
    loader.register((parser) => new VRMLoaderPlugin(parser));
    const gltf = await loader.parseAsync(buf.slice(0), '');
    const vrm = gltf.userData.vrm as VRM | undefined;
    if (!vrm) {
      errors.push(`${url}: no VRM extension`);
      continue;
    }
    VRMUtils.removeUnnecessaryVertices(gltf.scene);
    VRMUtils.combineSkeletons(gltf.scene);
    // VRM 0.x models face -Z; normalise to VRM 1.0 (+Z) so callers never care.
    VRMUtils.rotateVRM0(vrm);
    vrm.scene.traverse((obj) => {
      obj.frustumCulled = false;
      if ((obj as THREE.Mesh).isMesh) {
        obj.castShadow = true;
        obj.receiveShadow = false;
      }
    });
    return { vrm, url, isFallback: i > 0 };
  }
  throw new Error(`could not load any model:\n  ${errors.join('\n  ')}`);
}

/**
 * Tint hair materials (VRoid convention: material names contain "HAIR") so
 * several copies of the same placeholder model stay distinguishable.
 */
export function tintHair(vrm: VRM, color: THREE.ColorRepresentation): number {
  const tint = new THREE.Color(color);
  let count = 0;
  vrm.scene.traverse((obj) => {
    const mesh = obj as THREE.Mesh;
    if (!mesh.isMesh) return;
    const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
    for (const m of mats) {
      if (!/hair/i.test(m.name)) continue;
      const mat = m as THREE.Material & {
        color?: THREE.Color;
        shadeColorFactor?: THREE.Color;
        map?: THREE.Texture | null;
        shadeMultiplyTexture?: THREE.Texture | null;
      };
      // The sample's hair texture is dark brown; multiplying would just darken
      // the tint, so drop the albedo map and use a flat colour with a deeper shade.
      if (mat.map !== undefined) mat.map = null;
      if (mat.shadeMultiplyTexture !== undefined) mat.shadeMultiplyTexture = null;
      mat.color?.copy(tint);
      mat.shadeColorFactor?.copy(tint).multiplyScalar(0.62);
      mat.needsUpdate = true;
      count++;
    }
  });
  return count;
}
