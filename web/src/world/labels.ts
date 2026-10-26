import * as THREE from 'three';

/**
 * Text labels as sprites: the generic shapes of unknown kinds ([X-3]) and the
 * plot boards of the map view. Text from a plot is only ever drawn on a
 * canvas, never put into the page as markup.
 */

const FONT = '"LXGW WenKai", "PingFang SC", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif';
const cache = new Map<string, { tex: THREE.CanvasTexture; aspect: number; users: number }>();

export interface LabelStyle {
  /** Background and text colours. */
  bg?: string;
  ink?: string;
  /** Font size in canvas pixels. */
  px?: number;
}

function texture(text: string, style: LabelStyle): { tex: THREE.CanvasTexture; aspect: number } {
  const key = `${style.bg ?? ''}|${style.ink ?? ''}|${style.px ?? ''}|${text}`;
  const hit = cache.get(key);
  if (hit) {
    hit.users++;
    return hit;
  }
  const px = style.px ?? 40;
  const c = document.createElement('canvas');
  const g = c.getContext('2d')!;
  g.font = `700 ${px}px ${FONT}`;
  const w = Math.min(1024, Math.ceil(g.measureText(text).width) + px);
  c.width = w;
  c.height = Math.ceil(px * 1.6);
  const draw = () => {
    g.clearRect(0, 0, c.width, c.height);
    g.font = `700 ${px}px ${FONT}`;
    const r = c.height / 2;
    g.fillStyle = style.bg ?? 'rgba(255, 255, 255, 0.92)';
    g.beginPath();
    g.roundRect(1, 1, c.width - 2, c.height - 2, r - 1);
    g.fill();
    g.strokeStyle = 'rgba(43, 42, 76, 0.75)';
    g.lineWidth = 3;
    g.stroke();
    g.fillStyle = style.ink ?? '#2b2a4c';
    g.textAlign = 'center';
    g.textBaseline = 'middle';
    g.fillText(text, c.width / 2, c.height / 2 + px * 0.05, c.width - px * 0.6);
    tex.needsUpdate = true;
  };
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  draw();
  document.fonts?.ready.then(draw);
  const entry = { tex, aspect: c.width / c.height, users: 1 };
  cache.set(key, entry);
  // keep the cache small: forget textures nobody uses
  if (cache.size > 256) for (const [k, v] of cache) if (v.users <= 0) (v.tex.dispose(), cache.delete(k));
  return entry;
}

/** A label `height` metres tall (its width follows the text). */
export function makeLabel(text: string, height: number, style: LabelStyle = {}): THREE.Sprite {
  const t = texture(text, style);
  const mat = new THREE.SpriteMaterial({ map: t.tex, transparent: true, depthWrite: false });
  const s = new THREE.Sprite(mat);
  s.scale.set(height * t.aspect, height, 1);
  s.center.set(0.5, 0);
  s.renderOrder = 5;
  s.userData.labelKey = `${style.bg ?? ''}|${style.ink ?? ''}|${style.px ?? ''}|${text}`;
  return s;
}

export function disposeLabel(s: THREE.Sprite): void {
  const e = cache.get(s.userData.labelKey as string);
  if (e) e.users--;
  (s.material as THREE.SpriteMaterial).dispose();
  s.removeFromParent();
}
