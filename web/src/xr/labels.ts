import * as THREE from 'three';
import type { AvatarOverlay, OverlayMirror } from '../character/overlay';
import { revealedCount, type SpeechTiming } from '../character/speech';
import type { AgentStatus } from '../protocol';
import type { XRContext, XRModule } from './types';

// ---- canvas helpers (shared with the panel) ------------------------------------------

/** The page font (lxgw-wenkai-webfont, loaded by the page's CSS) and the overlay's fallbacks. */
export const UI_FONT = `"LXGW WenKai", "PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif`;
export const INK = '#2b2a4c';
/** The owner's accent (`--you` in the 2D page). */
export const YOU = '#7471c9';

export const font = (px: number, weight = 400) => `${weight} ${px}px ${UI_FONT}`;

/**
 * Make sure the faces `text` needs are loaded (the web font is split by
 * unicode range, so each new text may need another file). Resolves to true
 * when it was ready already; canvases paint after it resolves.
 */
export function ensureFont(css: string, text: string): Promise<boolean> {
  const fonts = document.fonts;
  if (!fonts) return Promise.resolve(true);
  try {
    if (fonts.check(css, text)) return Promise.resolve(true);
  } catch {
    return Promise.resolve(true);
  }
  return fonts.load(css, text).then(
    () => false,
    () => false,
  );
}

const widths = new Map<string, Map<string, number>>();

/** Width of one character in the context's current font (cached per font). */
export function charWidth(g: CanvasRenderingContext2D, ch: string): number {
  let m = widths.get(g.font);
  if (!m) widths.set(g.font, (m = new Map()));
  let w = m.get(ch);
  if (w === undefined) m.set(ch, (w = g.measureText(ch).width));
  return w;
}

/** Closing punctuation hangs at the end of a line instead of starting the next one. */
const CLOSING = new Set(Array.from('，。！？、；：」』）》〉】…,.!?;:)]}~～”’'));
const WORD = /[A-Za-z0-9_'’-]/;

/**
 * Break `chars` into lines of at most `maxW` pixels in the context's current
 * font: CJK breaks between characters, Latin words move as a whole, closing
 * punctuation hangs. Writes [start, end) pairs into `out` and returns it.
 */
export function breakLines(g: CanvasRenderingContext2D, chars: string[], maxW: number, out: number[] = []): number[] {
  out.length = 0;
  let start = 0;
  let x = 0;
  let i = 0;
  while (i < chars.length) {
    const ch = chars[i];
    if (ch === '\n') {
      out.push(start, i);
      start = ++i;
      x = 0;
      continue;
    }
    let j = i + 1;
    if (WORD.test(ch)) while (j < chars.length && WORD.test(chars[j])) j++;
    let w = 0;
    for (let k = i; k < j; k++) w += charWidth(g, chars[k]);
    if (x > 0 && x + w > maxW && !(j === i + 1 && CLOSING.has(ch))) {
      out.push(start, i);
      start = i;
      x = 0;
      if (ch === ' ') {
        start = ++i;
        continue;
      }
    }
    if (w > maxW) {
      // a word longer than a line: break it by characters
      for (let k = i; k < j; k++) {
        const cw = charWidth(g, chars[k]);
        if (x > 0 && x + cw > maxW) {
          out.push(start, k);
          start = k;
          x = 0;
        }
        x += cw;
      }
    } else x += w;
    i = j;
  }
  if (start < chars.length) out.push(start, chars.length);
  return out;
}

/** A rounded rectangle path (CanvasRenderingContext2D.roundRect is not everywhere yet). */
export function roundRect(g: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number): void {
  r = Math.min(r, w / 2, h / 2);
  g.beginPath();
  g.moveTo(x + r, y);
  g.arcTo(x + w, y, x + w, y + h, r);
  g.arcTo(x + w, y + h, x, y + h, r);
  g.arcTo(x, y + h, x, y, r);
  g.arcTo(x, y, x + w, y, r);
  g.closePath();
}

/** `#rrggbb` mixed toward `#rrggbb` (t = share of the second), as a CSS colour. */
export function mixColor(a: string, b: string, t: number): string {
  const pa = parseInt(a.slice(1), 16);
  const pb = parseInt(b.slice(1), 16);
  const ch = (s: number) => Math.round(((pa >> s) & 255) * (1 - t) + ((pb >> s) & 255) * t);
  return `rgb(${ch(16)}, ${ch(8)}, ${ch(0)})`;
}

/**
 * How canvases reach the GPU: as a CanvasTexture, or (`data`) copied through
 * getImageData into a DataTexture, for browsers whose canvas uploads go stale
 * (visionOS 1.1 had such a bug). `check` is the result of `checkCanvasUpload`.
 */
export const CANVAS_UPLOAD: { mode: 'canvas' | 'data'; check: 'unchecked' | 'ok' | 'stale' | 'error' } = {
  mode: 'canvas',
  check: 'unchecked',
};

/**
 * Whether a CanvasTexture really updates on the GPU: paint red, render it into
 * a 4x4 target and read it back, then paint green and read again. 'stale'
 * switches every CanvasSurface to the DataTexture path. Costs one sync readback.
 */
export function checkCanvasUpload(renderer: THREE.WebGLRenderer): 'ok' | 'stale' | 'error' {
  const c = document.createElement('canvas');
  c.width = c.height = 4;
  const g = c.getContext('2d');
  if (!g) return 'error';
  const tex = new THREE.CanvasTexture(c);
  tex.generateMipmaps = false;
  tex.minFilter = tex.magFilter = THREE.NearestFilter;
  const rt = new THREE.WebGLRenderTarget(4, 4);
  const scene = new THREE.Scene();
  const cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 2);
  const geo = new THREE.PlaneGeometry(2, 2);
  const mat = new THREE.MeshBasicMaterial({ map: tex, toneMapped: false });
  const quad = new THREE.Mesh(geo, mat);
  quad.position.z = -1;
  scene.add(quad);
  const px = new Uint8Array(4);
  const prev = renderer.getRenderTarget();
  const xrOn = renderer.xr.enabled;
  const read = (css: string): 'r' | 'g' | '?' => {
    g.fillStyle = css;
    g.fillRect(0, 0, 4, 4);
    tex.needsUpdate = true;
    renderer.setRenderTarget(rt);
    renderer.render(scene, cam);
    renderer.readRenderTargetPixels(rt, 1, 1, 1, 1, px);
    return px[0] > 160 && px[1] < 96 ? 'r' : px[1] > 160 && px[0] < 96 ? 'g' : '?';
  };
  try {
    // like the pond's reflection: render with the XR camera switched off
    renderer.xr.enabled = false;
    const first = read('#ff0000');
    const second = read('#00ff00');
    return first === 'r' && second === 'g' ? 'ok' : first === 'r' ? 'stale' : 'error';
  } catch (err) {
    console.warn('[xr] canvas texture check failed', err);
    return 'error';
  } finally {
    renderer.xr.enabled = xrOn;
    renderer.setRenderTarget(prev);
    rt.dispose();
    tex.dispose();
    geo.dispose();
    mat.dispose();
  }
}

/**
 * A 2D canvas shown on a mesh: its texture and an unlit, untonemapped
 * material. Paint into `g`, then `commit()` (once per repaint).
 */
export class CanvasSurface {
  readonly canvas: HTMLCanvasElement;
  readonly g: CanvasRenderingContext2D;
  readonly material: THREE.MeshBasicMaterial;
  private texture: THREE.Texture;
  private data: Uint8Array | null = null;
  /** Canvas rows (top-down) that `crop` shows: the only ones `data` mode reads back. */
  private rowFrom = 0;
  private rows: number;

  constructor(
    readonly width: number,
    readonly height: number,
    anisotropy: number,
  ) {
    this.canvas = document.createElement('canvas');
    this.canvas.width = width;
    this.canvas.height = height;
    this.rows = height;
    this.g = this.canvas.getContext('2d')!;
    this.texture = new THREE.CanvasTexture(this.canvas);
    this.setup(this.texture, anisotropy);
    this.material = new THREE.MeshBasicMaterial({
      map: this.texture,
      transparent: true,
      depthTest: false,
      depthWrite: false,
      toneMapped: false,
      fog: false,
    });
  }

  /** The visible part of the canvas (pixels from the left, from the bottom); the rest is cropped. */
  crop(x: number, y: number, w: number, h: number): void {
    this.texture.offset.set(x / this.width, y / this.height);
    this.texture.repeat.set(w / this.width, h / this.height);
    this.rowFrom = Math.max(0, Math.floor(this.height - y - h));
    this.rows = Math.min(this.height, Math.ceil(this.height - y)) - this.rowFrom;
  }

  /** Upload what was painted. */
  commit(): void {
    if (CANVAS_UPLOAD.mode === 'data' && !this.data) this.toData();
    if (this.data && this.rows > 0) {
      // the shown rows only (a bubble's crop is often a small part): the readback allocates what it reads
      const rows = this.g.getImageData(0, this.rowFrom, this.width, this.rows).data;
      this.data.set(rows, this.rowFrom * this.width * 4);
    }
    this.texture.needsUpdate = true;
  }

  dispose(): void {
    this.texture.dispose();
    this.material.dispose();
  }

  private setup(t: THREE.Texture, anisotropy: number): void {
    t.colorSpace = THREE.SRGBColorSpace;
    t.anisotropy = anisotropy;
  }

  private toData(): void {
    const data = new Uint8Array(this.width * this.height * 4);
    const t = new THREE.DataTexture(data, this.width, this.height, THREE.RGBAFormat);
    this.setup(t, this.texture.anisotropy);
    t.flipY = true; // canvas rows run top-down
    t.generateMipmaps = true;
    t.minFilter = THREE.LinearMipmapLinearFilter;
    t.magFilter = THREE.LinearFilter;
    t.offset.copy(this.texture.offset);
    t.repeat.copy(this.texture.repeat);
    this.texture.dispose();
    this.texture = t;
    this.data = data;
    this.material.map = t;
    this.material.needsUpdate = true;
  }
}

// ---- labels ------------------------------------------------------------------------------

/** Radians per canvas pixel: labels keep about this angular size (text ~0.85 degrees high). */
const PX_RAD = 0.00037;
/** The angular size holds between these distances; nearer labels grow, farther ones shrink. */
const NEAR = 1.2;
const FAR = 9;
const TAG_W = 512;
const TAG_H = 80;
const TAG_PILL = 62;
const BUBBLE_W = 768;
const BUBBLE_H = 640;
/** Gap between the tag and the bubble's tail (canvas pixels). */
const GAP = 12;
const MAX_LINES = 7;
const REPAINT_MS = 1000 / 15;
const POP_MS = 240;
const FADE_MS = 320;
/** How often a tag looks whether her name changed (a presence update renames her; no event reaches the label). */
const NAME_CHECK_MS = 1000;

/** Bubble looks per tone, after ui/tones.css. */
const TONES: Record<string, { paper?: string; ink?: string; border?: string; radius?: number; bold?: boolean; dashed?: boolean; scale?: number }> = {
  cheerful: { paper: '#fffaf0' },
  excited: { paper: '#fff6e6', bold: true },
  gentle: { paper: '#fbf8ff', border: 'rgba(43, 42, 76, 0.55)', radius: 60 },
  sad: { paper: '#f2f5fb', ink: '#4a5470' },
  serious: { radius: 24 },
  shy: { paper: '#fff3f6', scale: 0.92 },
  angry: { paper: '#fff1ee', border: '#9b2c2c' },
  fearful: { dashed: true },
};

const STATUS_LABEL: Partial<Record<AgentStatus, string>> = { thinking: '思考中', sleeping: '睡着了', working: '用电脑' };

const clamp = (x: number, a: number, b: number) => (x < a ? a : x > b ? b : x);
const wrapAngle = (a: number) => Math.atan2(Math.sin(a), Math.cos(a));

interface Speech {
  chars: string[];
  timing: SpeechTiming;
  start: number;
  hideAt: number;
  /** [start, end) per line of the full text. */
  lines: number[];
  px: number;
  lineH: number;
  tone: string | null;
  /** Layout done (fonts loaded); the bubble shows from then on. */
  ready: boolean;
  shown: number;
  lastPaint: number;
}

/** One character's name tag and speech bubble, fed by her DOM overlay (`OverlayMirror`). */
class Label implements OverlayMirror {
  readonly group = new THREE.Group();
  private readonly tag: CanvasSurface;
  private readonly bubble: CanvasSurface;
  private readonly tagMesh: THREE.Mesh;
  private readonly bubbleMesh: THREE.Mesh;
  private statusNow: AgentStatus = 'idle';
  private toneNow: string | null = null;
  private tagDirty = true;
  private tagW = 0;
  private bubbleWpx = 0;
  private bubbleHpx = 0;
  private speech: Speech | null = null;
  /** Bumped on every new line: a font load for an older one is ignored. */
  private gen = 0;

  // per-frame state for stacking (angular pixels, see XRLabels.update)
  visible = false;
  bubbleOn = false;
  ax = 0;
  ay = 0;
  k = 1;
  lift = 0;

  /** The name the tag shows now (repainted when the presence's name changes), and when that was last checked. */
  private painted = '';
  private nameCheckedAt = -Infinity;

  constructor(
    readonly id: string,
    readonly overlay: AvatarOverlay,
    geometry: THREE.BufferGeometry,
    anisotropy: number,
    private readonly fontsReady: () => boolean,
    /** Her name and accent colour now (the world view's `memberStyle`). */
    readonly style: () => { name: string; color: string },
  ) {
    this.group.name = `xr-label:${id}`;
    this.tag = new CanvasSurface(TAG_W, TAG_H, anisotropy);
    this.bubble = new CanvasSurface(BUBBLE_W, BUBBLE_H, anisotropy);
    this.tagMesh = new THREE.Mesh(geometry, this.tag.material);
    this.bubbleMesh = new THREE.Mesh(geometry, this.bubble.material);
    this.tagMesh.renderOrder = 5;
    this.bubbleMesh.renderOrder = 6;
    this.bubbleMesh.visible = false;
    this.group.add(this.tagMesh, this.bubbleMesh);
    // the shared geometry's bounds do not match the scaled meshes
    this.tagMesh.frustumCulled = false;
    this.bubbleMesh.frustumCulled = false;
  }

  // ---- OverlayMirror -------------------------------------------------------------

  say(text: string, timing: SpeechTiming, now: number): void {
    const chars = Array.from(text);
    const long = chars.length > 70;
    const look = (this.toneNow && TONES[this.toneNow]) || {};
    const px = Math.round((long ? 36 : 40) * (look.scale ?? 1));
    const s: Speech = {
      chars,
      timing,
      start: now,
      hideAt: now + timing.totalMs,
      lines: [],
      px,
      lineH: Math.round(px * 1.45),
      tone: this.toneNow,
      ready: false,
      shown: -1,
      lastPaint: -Infinity,
    };
    this.speech = s;
    const gen = ++this.gen;
    const css = font(px, look.bold ? 700 : 400);
    void ensureFont(css, text).then(() => {
      if (gen !== this.gen || this.speech !== s) return;
      const g = this.bubble.g;
      g.font = css;
      breakLines(g, chars, (long ? 16 : 14) * px, s.lines);
      s.ready = true;
    });
  }

  status(status: AgentStatus): void {
    if (status === this.statusNow) return;
    this.statusNow = status;
    this.tagDirty = true;
  }

  /** Paint the tag again (its glyphs finished loading). */
  refresh(): void {
    this.tagDirty = true;
  }

  tone(tone: string | null): void {
    this.toneNow = tone;
  }

  away(): void {
    // immersed, "away" is relative to the owner's own area (computed every frame)
  }

  // ---- per frame -------------------------------------------------------------------

  /** Advance the bubble (reveal, repaint, pop and fade); `t` on the performance.now() clock. */
  tick(t: number, away: boolean): void {
    if (!this.tagDirty && t - this.nameCheckedAt >= NAME_CHECK_MS) {
      this.nameCheckedAt = t;
      if (this.style().name !== this.painted) this.tagDirty = true;
    }
    if (this.tagDirty && this.fontsReady()) this.paintTag();
    const tagOpacity = away ? 0.5 : 1;
    this.tag.material.opacity = tagOpacity;
    const tagScale = away ? 0.88 : 1;
    this.tagMesh.scale.set(this.tagW * tagScale, TAG_H * tagScale, 1);
    const s = this.speech;
    if (s && t > s.hideAt) {
      this.speech = null;
      this.bubbleMesh.visible = false;
    }
    this.bubbleOn = false;
    if (!s || !s.ready || t > s.hideAt) return;
    const n = Math.min(s.chars.length, revealedCount(s.chars, s.timing.charMs, t - s.start) + 1);
    if (n !== s.shown && t - s.lastPaint >= REPAINT_MS) {
      s.shown = n;
      s.lastPaint = t;
      this.paintBubble(s);
    }
    if (s.shown < 0) return;
    const age = t - s.start;
    const pop = age >= POP_MS ? 1 : 0.6 + 0.4 * easeOutBack(age / POP_MS);
    const fade = clamp((s.hideAt - t) / FADE_MS, 0, 1);
    this.bubble.material.opacity = fade * (away ? 0.75 : 1);
    this.bubbleMesh.scale.set(this.bubbleWpx * pop, this.bubbleHpx * pop, 1);
    this.bubbleMesh.position.y = (TAG_H + GAP) * tagScale + this.lift;
    this.bubbleMesh.visible = true;
    this.bubbleOn = true;
  }

  get bubbleW(): number {
    return this.bubbleWpx;
  }

  get bubbleH(): number {
    return this.bubbleHpx;
  }

  /** Re-place the bubble after stacking changed `lift`. */
  placeBubble(away: boolean): void {
    this.bubbleMesh.position.y = (TAG_H + GAP) * (away ? 0.88 : 1) + this.lift;
  }

  dispose(): void {
    this.group.removeFromParent();
    this.tag.dispose();
    this.bubble.dispose();
  }

  // ---- painting ----------------------------------------------------------------------

  private paintTag(): void {
    this.tagDirty = false;
    const g = this.tag.g;
    const { name, color } = this.style();
    this.painted = name;
    const status = this.statusNow;
    const label = STATUS_LABEL[status] ?? '';
    g.clearRect(0, 0, TAG_W, TAG_H);
    g.font = font(34, 700);
    const nameW = Math.min(300, g.measureText(name).width);
    g.font = font(26);
    const labelW = label ? g.measureText(label).width + 6 : 0;
    const glyphW = status === 'idle' ? 0 : status === 'working' ? 40 : 34;
    const extra = glyphW ? 12 + glyphW + labelW : 0;
    const w = Math.min(TAG_W - 8, Math.ceil(28 + nameW + extra + 28));
    const x0 = (TAG_W - w) / 2;
    const y0 = (TAG_H - TAG_PILL) / 2;
    g.save();
    roundRect(g, x0 + 3, y0 + 3, w - 6, TAG_PILL - 6, TAG_PILL / 2);
    g.fillStyle = color;
    g.fill();
    g.lineWidth = 3.5;
    g.strokeStyle = 'rgba(43, 42, 76, 0.85)';
    g.stroke();
    g.fillStyle = INK;
    g.textBaseline = 'middle';
    g.font = font(34, 700);
    const cy = TAG_H / 2 + 1;
    g.fillText(name, x0 + 28, cy, 300);
    let x = x0 + 28 + nameW + 12;
    drawStatusGlyph(g, status, x, cy);
    if (label) {
      x += glyphW + 4;
      g.font = font(26);
      g.fillText(label, x, cy + 1);
    }
    g.restore();
    this.tagW = w;
    this.tag.crop(x0, 0, w, TAG_H);
    this.tag.commit();
  }

  private paintBubble(s: Speech): void {
    const g = this.bubble.g;
    const look = (s.tone && TONES[s.tone]) || {};
    const pad = Math.round(s.px * 0.85);
    const padY = Math.round(s.px * 0.55);
    const border = 4.5;
    const tail = 30;
    const sx = 9;
    const sy = 11;
    const nLines = s.lines.length / 2;
    const rows = Math.min(MAX_LINES, nLines);
    g.font = font(s.px, look.bold ? 700 : 400);
    // the bubble has its final size from the start (as in 2D): widest line of the whole text
    let textW = 0;
    for (let i = 0; i < nLines; i++) textW = Math.max(textW, lineWidth(g, s.chars, s.lines[2 * i], s.lines[2 * i + 1]));
    const bw = Math.ceil(textW + 2 * pad);
    const bh = rows * s.lineH + 2 * padY;
    const w = Math.min(BUBBLE_W, bw + sx + 2 * border);
    const h = Math.min(BUBBLE_H, bh + tail + sy + 2 * border);
    const x0 = (BUBBLE_W - w) / 2 + border;
    const y0 = BUBBLE_H - h + border;
    const r = look.radius ?? 47;
    g.clearRect(0, BUBBLE_H - h - 2, BUBBLE_W, h + 2);
    g.save();
    // offset shadow in the accent colour, body, tail
    roundRect(g, x0 + sx, y0 + sy, bw, bh, r);
    g.fillStyle = this.style().color;
    g.fill();
    roundRect(g, x0, y0, bw, bh, r);
    g.fillStyle = look.paper ?? '#ffffff';
    g.fill();
    g.lineWidth = border;
    g.strokeStyle = look.border ?? INK;
    if (look.dashed) g.setLineDash([12, 8]);
    g.stroke();
    g.setLineDash([]);
    const cx = x0 + bw / 2;
    g.beginPath();
    g.moveTo(cx - 14, y0 + bh - border);
    g.lineTo(cx, y0 + bh + tail - border - 2);
    g.lineTo(cx + 14, y0 + bh - border);
    g.closePath();
    g.fill();
    g.beginPath();
    g.moveTo(cx - 14, y0 + bh);
    g.lineTo(cx, y0 + bh + tail - border - 2);
    g.lineTo(cx + 14, y0 + bh);
    g.stroke();
    // the revealed text; beyond MAX_LINES the window scrolls with the reveal
    g.fillStyle = look.ink ?? INK;
    g.textBaseline = 'middle';
    let last = 0;
    for (let i = 0; i < nLines; i++) if (s.lines[2 * i] < s.shown) last = i;
    const first = Math.max(0, Math.min(last - rows + 1, nLines - rows));
    for (let row = 0; row < rows; row++) {
      const i = first + row;
      const a = s.lines[2 * i];
      const b = Math.min(s.lines[2 * i + 1], s.shown);
      if (b <= a) break;
      g.fillText(s.chars.slice(a, b).join(''), x0 + pad, y0 + padY + row * s.lineH + s.lineH / 2 + 1);
    }
    g.restore();
    this.bubbleWpx = w;
    this.bubbleHpx = h;
    this.bubble.crop((BUBBLE_W - w) / 2, 0, w, h);
    this.bubble.commit();
  }
}

function lineWidth(g: CanvasRenderingContext2D, chars: string[], a: number, b: number): number {
  let w = 0;
  for (let i = a; i < b; i++) w += charWidth(g, chars[i]);
  return w;
}

function easeOutBack(x: number): number {
  const c1 = 1.70158;
  const c3 = c1 + 1;
  return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2;
}

/** The tag's status mark (static: thinking dots, speaking bars, sleeping z's, a laptop). */
function drawStatusGlyph(g: CanvasRenderingContext2D, status: AgentStatus, x: number, cy: number): void {
  g.fillStyle = INK;
  g.strokeStyle = INK;
  switch (status) {
    case 'thinking':
      for (let i = 0; i < 3; i++) {
        g.globalAlpha = 0.45 + 0.27 * i;
        g.beginPath();
        g.arc(x + 5 + i * 11, cy + (i === 1 ? -3 : 0), 4.5, 0, Math.PI * 2);
        g.fill();
      }
      g.globalAlpha = 1;
      break;
    case 'speaking':
      for (let i = 0; i < 3; i++) {
        const h = [14, 24, 17][i];
        roundRect(g, x + 3 + i * 10, cy - h / 2, 6, h, 3);
        g.fill();
      }
      break;
    case 'sleeping':
      g.font = font(20, 700);
      g.fillText('z', x + 1, cy + 5);
      g.font = font(25, 700);
      g.fillText('z', x + 11, cy);
      g.font = font(30, 700);
      g.fillText('z', x + 23, cy - 5);
      break;
    case 'working':
      g.lineWidth = 3;
      g.lineCap = 'round';
      roundRect(g, x + 6, cy - 13, 28, 18, 3);
      g.stroke();
      g.beginPath();
      g.moveTo(x + 1, cy + 10);
      g.lineTo(x + 39, cy + 10);
      g.stroke();
      g.beginPath();
      g.arc(x + 20, cy - 4, 2.6, 0, Math.PI * 2);
      g.fill();
      break;
    default:
  }
}

/**
 * Name tags, status and speech bubbles as 3D billboards while immersed (the
 * DOM overlays are invisible in XR). Each character's label mirrors her DOM
 * overlay (same bubble text and timing), sits above her head, faces the
 * owner, keeps a near-constant angular size, fades when she is in another
 * area, and bubbles stack so they do not cover each other.
 */
export class XRLabels implements XRModule {
  private readonly labels = new Map<string, Label>();
  /** The same labels as an array: the per-frame loop iterates without allocating. */
  private list: Label[] = [];
  private readonly geometry = new THREE.PlaneGeometry(1, 1).translate(0, 0.5, 0);
  private active = false;
  private version = -1;
  private fontsLoaded = false;
  private checked = false;
  private readonly head = new THREE.Vector3();
  private readonly anchor = new THREE.Vector3();
  private readonly vis: Label[] = [];
  private readonly away = new Map<Label, boolean>();

  constructor(private readonly ctx: XRContext) {
    if (ctx.params.get('canvastex') === 'data') CANVAS_UPLOAD.mode = 'data';
  }

  start(): void {
    this.active = true;
    this.version = -1;
    this.sync();
    // the tags paint once the name glyphs are loaded (bubbles wait for their own text)
    const names = [...this.labels.values()].map((l) => l.style().name).join('') || '天野';
    void Promise.all([ensureFont(font(34, 700), names), ensureFont(font(26), '思考中睡着了用电脑'), ensureFont(font(30, 700), 'z')]).then(() => {
      this.fontsLoaded = true;
    });
  }

  end(): void {
    this.active = false;
    for (const l of this.labels.values()) {
      l.overlay.setMirror(null);
      l.dispose();
    }
    this.labels.clear();
    this.list = [];
    this.away.clear();
  }

  layoutChanged(): void {
    // labels live in the scene, not in a plot: only the characters may have changed
    this.version = -1;
  }

  update(): void {
    if (!this.active) return;
    const { rig, view, renderer } = this.ctx;
    if (!this.checked) {
      // once per page: do canvas uploads really reach the GPU here? (see CANVAS_UPLOAD)
      this.checked = true;
      if (CANVAS_UPLOAD.check === 'unchecked') {
        CANVAS_UPLOAD.check = checkCanvasUpload(renderer);
        if (CANVAS_UPLOAD.check === 'stale') CANVAS_UPLOAD.mode = 'data';
      }
    }
    if (view.agentsVersion !== this.version) this.sync();
    const t = performance.now();
    const head = rig.headPosition(this.head);
    const yaw = rig.headYaw();
    const ownerArea = rig.area();
    const plot = view.focusView();
    const vis = this.vis;
    vis.length = 0;
    for (let i = 0; i < this.list.length; i++) {
      const l = this.list[i];
      // only characters drawn in the focus plot (the overlay is hidden for the others, as in 2D)
      const av = plot && !l.overlay.hidden && view.agentPlot(l.id) === plot.key && view.agentShown(l.id) ? view.avatarOf(l.id) : null;
      if (!av || !plot) {
        l.group.visible = false;
        l.visible = false;
        continue;
      }
      const p = av.getHeadAnchor(this.anchor, 0.2);
      const away = (view.agentArea(l.id) ?? plot.areaAt(av.position.x, av.position.z)) !== ownerArea;
      this.away.set(l, away);
      const dx = p.x - head.x;
      const dy = p.y - head.y;
      const dz = p.z - head.z;
      const d = Math.max(0.05, Math.sqrt(dx * dx + dy * dy + dz * dz));
      const dc = clamp(d, NEAR, FAR);
      l.group.visible = true;
      l.visible = true;
      l.group.position.copy(p);
      l.group.lookAt(head);
      l.group.scale.setScalar(dc * PX_RAD);
      l.lift = 0;
      l.tick(t, away);
      if (l.bubbleOn) {
        // angular position in "pixels" (PX_RAD each); a label pixel spans k of them
        l.k = dc / d;
        l.ax = wrapAngle(Math.atan2(dx, dz) - yaw) / PX_RAD;
        l.ay = Math.atan2(dy, Math.sqrt(dx * dx + dz * dz)) / PX_RAD;
        vis.push(l);
      }
    }
    this.stack();
  }

  /** Push overlapping bubbles apart (the higher one moves up), as the 2D overlay layer does. */
  private stack(): void {
    const vis = this.vis;
    if (vis.length < 2) return;
    for (let iter = 0; iter < 4; iter++) {
      let moved = false;
      for (let i = 0; i < vis.length; i++) {
        for (let j = i + 1; j < vis.length; j++) {
          const a = vis[i];
          const b = vis[j];
          const aw = a.bubbleW * a.k;
          const bw = b.bubbleW * b.k;
          const overlapX = Math.min(a.ax + aw / 2, b.ax + bw / 2) - Math.max(a.ax - aw / 2, b.ax - bw / 2);
          if (overlapX <= 0) continue;
          const aBottom = a.ay + (TAG_H + GAP + a.lift) * a.k;
          const bBottom = b.ay + (TAG_H + GAP + b.lift) * b.k;
          const aTop = aBottom + a.bubbleH * a.k;
          const bTop = bBottom + b.bubbleH * b.k;
          const overlapY = Math.min(aTop, bTop) - Math.max(aBottom, bBottom);
          if (overlapY <= -6) continue;
          const up = aTop > bTop ? a : b;
          up.lift += (overlapY + 8) / up.k;
          moved = true;
        }
      }
      if (!moved) break;
    }
    for (let i = 0; i < vis.length; i++) vis[i].placeBubble(this.away.get(vis[i]) ?? false);
  }

  /** Characters came or went: add and remove labels. */
  private sync(): void {
    this.version = this.ctx.view.agentsVersion;
    const ids = new Set(this.ctx.view.agentIds);
    for (const [id, l] of this.labels) {
      const overlay = this.ctx.view.overlayOf(id);
      if (ids.has(id) && overlay === l.overlay) continue;
      l.overlay.setMirror(null);
      l.dispose();
      this.labels.delete(id);
      this.away.delete(l);
    }
    const aniso = Math.min(4, this.ctx.renderer.capabilities.getMaxAnisotropy());
    for (const id of ids) {
      if (this.labels.has(id)) continue;
      const overlay = this.ctx.view.overlayOf(id);
      if (!overlay) continue;
      const view = this.ctx.view;
      const l = new Label(id, overlay, this.geometry, aniso, () => this.fontsLoaded, () => view.memberStyle(id));
      this.labels.set(id, l);
      this.ctx.scene.add(l.group);
      overlay.setMirror(l);
      // a character who arrives later may need other glyphs than the ones loaded at the start
      if (this.fontsLoaded) void ensureFont(font(34, 700), l.style().name).then((ready) => ready || l.refresh());
    }
    this.list = [...this.labels.values()];
  }
}
