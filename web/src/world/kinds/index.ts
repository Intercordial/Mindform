import * as THREE from 'three';
import { kindBase, type PlotElement, type Vec3 } from '../../protocol';
import { toon } from '../materials';
import { placedBox } from '../pick';
import { drawnKind, extent as extentOf } from '../plot-math';
import { FURNITURE } from './furniture';
import { GARDEN_KINDS } from './garden';
import { OUTDOOR_KINDS } from './outdoor';
import type { ElementInstance, KindContext, KindRenderer } from './types';

export type { ElementInstance, KindContext, KindRenderer } from './types';

/**
 * Rendering by kind (design §9): one renderer per standard kind this client
 * knows, keyed by the kind without its version (`std/computer`) but used only
 * for the exact versions listed in plot-math `DRAWN_KINDS`; every other kind,
 * and the elements past a plot's detail budget, are drawn as a generic box of
 * the declared size with its label ([X-3]).
 */
export const KIND_RENDERERS: Record<string, KindRenderer> = Object.assign(
  Object.create(null) as Record<string, KindRenderer>,
  FURNITURE,
  GARDEN_KINDS,
  OUTDOOR_KINDS,
);

/** The element's box for the generic shape (see plot-math `extent`). */
export function extent(el: PlotElement, ctx: Pick<KindContext, 'info'>): Vec3 {
  return extentOf(el, ctx.info.kinds);
}

/** A soft colour per kind, so different unknown kinds are told apart. */
function kindColour(kind: string): THREE.Color {
  let h = 0;
  for (const ch of kind) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return new THREE.Color().setHSL((h % 360) / 360, 0.35, 0.72);
}

/** The generic shape: a box of the kind's size, standing on its position, with its label. */
export const genericElement: KindRenderer = (el, ctx) => {
  const [sx, sy, sz] = extent(el, ctx).map((v) => THREE.MathUtils.clamp(v, 0.05, 64));
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(sx, sy, sz).translate(0, sy / 2, 0), toon(kindColour(el.kind)));
  // large flat faces under a wide shadow box only catch acne: they cast, they don't receive
  mesh.castShadow = true;
  const g = new THREE.Group();
  g.name = `element:${el.id}`;
  g.add(mesh);
  const pos = ctx.toPlot(el.pos);
  g.position.copy(pos);
  g.rotation.y = THREE.MathUtils.degToRad(el.yaw);
  const name = ctx.label(el) + (el.attributed ? '' : '（无署名）');
  const pick = placedBox({ x: -sx / 2, y: 0, z: -sz / 2 }, { x: sx / 2, y: sy, z: sz / 2 }, pos, g.rotation.y);
  return {
    object: g,
    pick: pick ? [pick] : [],
    footprint: { hx: sx / 2, hz: sz / 2 },
    anchor: pos.clone().add(new THREE.Vector3(0, sy * 0.6, 0)),
    label: { text: name, at: pos.clone().add(new THREE.Vector3(0, sy + 0.15, 0)) },
  } satisfies ElementInstance;
};

/**
 * Draw one element with its kind's renderer (a kind this client knows, within
 * the plot's detail budget), or generically. A renderer that throws gets the
 * generic shape.
 */
export function renderElement(el: PlotElement, ctx: KindContext): ElementInstance {
  const r = drawnKind(el.kind) && ctx.detailed.has(el.id) ? KIND_RENDERERS[kindBase(el.kind)] : undefined;
  if (r) {
    try {
      return r(el, ctx);
    } catch (err) {
      console.warn(`[plot] could not draw ${el.id} (${el.kind}):`, err);
    }
  }
  return genericElement(el, ctx);
}
