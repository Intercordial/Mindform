import * as THREE from 'three';
import { characterStyle } from '../characters';
import type { Caption } from '../media/media-controls';
import type { ConnectionState } from '../net/world-client';
import type { TranscriptEntry } from '../world/world-view';
import { CanvasSurface, INK, YOU, breakLines, charWidth, ensureFont, font, mixColor, roundRect } from './labels';
import type { Telemetry } from './telemetry';
import type { PointerPhase, XRContext, XRModule, XRSurface } from './types';

/**
 * The notebook: 0.40 x 0.26 m, 0.6 m ahead of the eyes (0.75 m away, 30
 * degrees wide), 0.45 m below them and 28 degrees to the left: below the
 * characters and clear of the floor straight ahead (where a teleport pinch
 * looks at any distance), read with a glance down. A canvas pixel is about a
 * headset pixel there.
 */
const SIZE_W = 0.4;
const SIZE_H = (SIZE_W * 9) / 14;
const AHEAD = 0.6;
const BELOW = 0.45;
const LEFT = THREE.MathUtils.degToRad(28);
/**
 * It comes back when it has been out of view this long (it rests ~45 degrees
 * off a level line of sight: past this the owner turned ~16 degrees away from
 * it), or the owner moved away from it. A teleport, spawn or snap turn puts it
 * back at once.
 */
const OUT_OF_VIEW = THREE.MathUtils.degToRad(55);
const OUT_OF_VIEW_MS = 2000;
const LEFT_BEHIND_M = 1.6;
const GLIDE_TAU = 0.16;
const W = 1024;
const H = Math.round((W * SIZE_H) / SIZE_W);
const REPAINT_MS = 100;
const DEBUG_REPAINT_MS = 500;
/** Hover rays (controllers) arrive every frame; when they stop, the highlight goes. */
const HOVER_MS = 150;
const KEEP_ENTRIES = 8;
const SHOW_ENTRIES = 6;

const PAD = 44;
const TEXT_PX = 26;
const LINE_H = 37;
const TOP = 86;
const CAPTION_Y = 448;
const STATUS_Y = 492;
const BUTTONS_Y = 532;
const BUTTON_H = 84;

/** Short names for the in-world lines ("正对着铃", "→ 天野"). */
const SHORT: Record<string, string> = { sora: '天野', yui: '铃', nana: '奈奈' };
const shortName = (id: string) => (Object.hasOwn(SHORT, id) ? SHORT[id] : characterStyle(id).name);

type ButtonId = 'audio' | 'handsfree' | 'recentre' | 'exit' | 'debug' | 'reload';

interface Button {
  id: ButtonId;
  label: string;
  x: number;
  y: number;
  w: number;
  h: number;
  on: boolean;
  disabled: boolean;
}

interface Laid {
  first: string;
  rest: string;
}

/**
 * The owner's notebook while immersed: a world-locked page below the line of
 * sight with the connection, the last lines of the conversation, the live
 * caption, who the owner faces or talks to, and buttons (sound, hands-free,
 * recentre, leave VR; with `?debug=1` a debug page; [刷新] when a newer build
 * is waiting). It glides back into place when left behind or out of view.
 */
export class XRPanel implements XRModule, XRSurface {
  readonly id = 'panel';
  readonly mesh: THREE.Mesh;
  private readonly surface: CanvasSurface;
  private active = false;
  private placed = false;
  /** Where the rig stood when the panel was last placed (x, z, yaw): it jumps along when the rig jumps. */
  private rigX = 0;
  private rigZ = 0;
  private rigYaw = 0;
  private gliding = false;
  private outSince = 0;
  private dirty = true;
  private lastPaint = -Infinity;
  private page: 'talk' | 'debug' = 'talk';
  private buttons: Button[] = [];
  private hover: ButtonId | null = null;
  private hoverAt = 0;
  private pressed: ButtonId | null = null;
  private pressedInside = false;
  private entries: TranscriptEntry[] = [];
  private readonly laid = new WeakMap<TranscriptEntry, Laid>();
  private caption: Caption | null = null;
  private connection: ConnectionState | null = null;
  private unsubscribe: (() => void)[] = [];
  /** What the last paint showed of things that are polled. */
  private shown = { facing: null as string | null, reload: false, audio: '', retry: -1 };

  private readonly head = new THREE.Vector3();
  private readonly fwd = new THREE.Vector3();
  private readonly to = new THREE.Vector3();
  private readonly target = new THREE.Vector3();
  private readonly aim = new THREE.Object3D();

  constructor(
    private readonly ctx: XRContext,
    private readonly telemetry: Telemetry,
  ) {
    this.surface = new CanvasSurface(W, H, Math.min(4, ctx.renderer.capabilities.getMaxAnisotropy()));
    this.mesh = new THREE.Mesh(new THREE.PlaneGeometry(SIZE_W, SIZE_H), this.surface.material);
    this.mesh.name = 'xr-panel';
    this.mesh.renderOrder = 10;
    // the page keeps the feeds even before the first session, so the panel opens with the recent talk
    ctx.feed.onEntry((e) => this.addEntries([e]));
    ctx.feed.onHistory((list) => this.mergeHistory(list));
  }

  // ---- XRModule ------------------------------------------------------------------------

  start(): void {
    this.active = true;
    this.placed = false;
    this.page = 'talk';
    this.connection = this.ctx.feed.connection;
    this.unsubscribe = [
      this.ctx.feed.onCaption((c) => {
        this.caption = c;
        this.dirty = true;
      }),
      this.ctx.feed.onConnection((s) => {
        this.connection = s;
        this.dirty = true;
      }),
      this.ctx.media.onChange(() => (this.dirty = true)),
    ];
    this.ctx.scene.add(this.mesh);
    this.ctx.surfaces.add(this);
    this.dirty = true;
    for (const e of this.entries) this.loadFaces(e);
    const sample = '笔记本已连接正在连接断开秒后重试声音开关免提回到起点退出调试对话刷新恢复正在对说听着发送麦克风语音没有配置';
    void Promise.all([ensureFont(font(TEXT_PX), sample), ensureFont(font(TEXT_PX, 700), sample)]).then(() => (this.dirty = true));
  }

  end(): void {
    this.active = false;
    for (const off of this.unsubscribe) off();
    this.unsubscribe = [];
    this.ctx.surfaces.delete(this);
    this.mesh.removeFromParent();
    this.pressed = this.hover = null;
  }

  update(dt: number): void {
    if (!this.active) return;
    const t = performance.now();
    this.place(t, dt);
    if (this.hover && !this.pressed && t - this.hoverAt > HOVER_MS) {
      this.hover = null;
      this.dirty = true;
    }
    this.poll();
    const every = this.page === 'debug' ? DEBUG_REPAINT_MS : REPAINT_MS;
    if (this.page === 'debug' && t - this.lastPaint >= DEBUG_REPAINT_MS) this.dirty = true;
    if (this.dirty && t - this.lastPaint >= every) {
      this.dirty = false;
      this.lastPaint = t;
      this.paint();
    }
  }

  // ---- XRSurface -------------------------------------------------------------------------

  pointer(uv: THREE.Vector2, phase: PointerPhase | 'hover'): boolean {
    const b = this.buttonAt(uv.x * W, (1 - uv.y) * H);
    switch (phase) {
      case 'hover':
        this.hoverAt = performance.now();
        if (b?.id !== (this.hover ?? undefined)) {
          this.hover = b?.id ?? null;
          this.dirty = true;
        }
        break;
      case 'start':
        this.pressed = b && !b.disabled ? b.id : null;
        this.pressedInside = !!this.pressed;
        this.hover = this.pressed;
        this.hoverAt = performance.now();
        this.dirty = true;
        break;
      case 'move': {
        const inside = !!this.pressed && b?.id === this.pressed;
        if (inside !== this.pressedInside) {
          this.pressedInside = inside;
          this.dirty = true;
        }
        break;
      }
      case 'end':
        // a button acts when the select ends on the button it started on
        if (this.pressed && b?.id === this.pressed) this.act(this.pressed);
        this.pressed = null;
        this.dirty = true;
        break;
      case 'cancel':
        this.pressed = null;
        this.dirty = true;
        break;
    }
    return true; // the panel takes every ray that hits it (no teleporting through it)
  }

  // ---- placement -------------------------------------------------------------------------

  /** Where the panel belongs for the current head pose. */
  private targetPose(): void {
    const { rig } = this.ctx;
    const head = rig.headPosition(this.head);
    const yaw = rig.headYaw() + LEFT;
    this.target.set(head.x + Math.sin(yaw) * AHEAD, head.y - BELOW, head.z + Math.cos(yaw) * AHEAD);
    this.aim.position.copy(this.target);
    this.aim.lookAt(head);
  }

  private place(t: number, dt: number): void {
    const mesh = this.mesh;
    const rig = this.ctx.rig.group;
    // floor following only changes the rig's height; a teleport, a spawn or a snap turn moves or turns it
    if (!this.placed || rig.position.x !== this.rigX || rig.position.z !== this.rigZ || rig.rotation.y !== this.rigYaw) {
      this.targetPose();
      mesh.position.copy(this.target);
      mesh.quaternion.copy(this.aim.quaternion);
      this.placed = true;
      this.gliding = false;
      this.outSince = 0;
      this.rigX = rig.position.x;
      this.rigZ = rig.position.z;
      this.rigYaw = rig.rotation.y;
      return;
    }
    const head = this.ctx.rig.headPosition(this.head);
    const fwd = this.ctx.rig.headForward(this.fwd);
    this.to.copy(mesh.position).sub(head);
    const dist = this.to.length();
    const off = dist > 1e-3 ? Math.acos(THREE.MathUtils.clamp(this.to.dot(fwd) / dist, -1, 1)) : 0;
    if (off > OUT_OF_VIEW) {
      if (!this.outSince) this.outSince = t;
    } else this.outSince = 0;
    if (!this.pressed && (dist > LEFT_BEHIND_M || (this.outSince && t - this.outSince > OUT_OF_VIEW_MS))) {
      this.gliding = true;
      this.outSince = 0;
    }
    if (!this.gliding) return;
    this.targetPose();
    const k = 1 - Math.exp(-dt / GLIDE_TAU);
    mesh.position.lerp(this.target, k);
    mesh.quaternion.slerp(this.aim.quaternion, k);
    if (mesh.position.distanceToSquared(this.target) < 1e-4) this.gliding = false;
  }

  // ---- state -------------------------------------------------------------------------------

  private addEntries(list: TranscriptEntry[]): void {
    for (const e of list) {
      this.entries.push(e);
      if (this.active) this.loadFaces(e);
    }
    if (this.entries.length > KEEP_ENTRIES) this.entries.splice(0, this.entries.length - KEEP_ENTRIES);
    this.dirty = true;
  }

  /** The faces a line needs (the web font comes in unicode-range pieces); lay it out again once loaded. */
  private loadFaces(e: TranscriptEntry): void {
    void ensureFont(font(TEXT_PX), e.name + e.text).then((ready) => {
      if (ready) return;
      this.laid.delete(e);
      this.dirty = true;
    });
  }

  /** A snapshot's recent talk: lines not shown yet go before the live ones (they are older). */
  private mergeHistory(list: TranscriptEntry[]): void {
    const have = new Set(this.entries.map((e) => e.key).filter((k): k is string => !!k));
    const older = list.filter((e) => !e.key || !have.has(e.key)).slice(-KEEP_ENTRIES);
    const live = this.entries;
    this.entries = [];
    this.addEntries([...older, ...live]);
  }

  /** Things without events: the facing, a pending reload, the audio context, the reconnect countdown. */
  private poll(): void {
    const s = this.shown;
    const facing = this.ctx.presence.facing;
    const reload = this.telemetry.reloadPending;
    const audio = this.ctx.media.player.context?.state ?? 'none';
    const c = this.connection;
    const retry = c?.kind === 'waiting' ? Math.max(0, Math.ceil((c.retryAt - Date.now()) / 1000)) : -1;
    if (facing !== s.facing || reload !== s.reload || audio !== s.audio || retry !== s.retry) {
      s.facing = facing;
      s.reload = reload;
      s.audio = audio;
      s.retry = retry;
      this.dirty = true;
    }
  }

  /** Sound is on but the context does not run (visionOS suspends it at times). */
  private get audioStalled(): boolean {
    const ac = this.ctx.media.player.context;
    return !!ac && this.ctx.media.audioOn && ac.state !== 'running';
  }

  private act(id: ButtonId): void {
    const { media } = this.ctx;
    switch (id) {
      case 'audio':
        if (this.audioStalled) void media.player.context?.resume().catch(() => undefined);
        else void media.setAudio(!media.audioOn);
        break;
      case 'handsfree':
        if (media.voiceEnabled) media.handsFree = !media.handsFree;
        break;
      case 'recentre':
        this.ctx.rig.spawn();
        this.gliding = true;
        break;
      case 'exit':
        this.ctx.exit();
        break;
      case 'debug':
        this.page = this.page === 'debug' ? 'talk' : 'debug';
        break;
      case 'reload':
        this.telemetry.reloadNow();
        break;
    }
    this.dirty = true;
  }

  private buttonAt(x: number, y: number): Button | null {
    for (const b of this.buttons) if (x >= b.x && x <= b.x + b.w && y >= b.y && y <= b.y + b.h) return b;
    return null;
  }

  // ---- painting ------------------------------------------------------------------------------

  private paint(): void {
    const g = this.surface.g;
    g.clearRect(0, 0, W, H);
    g.save();
    // the page: offset shadow, paper, ink border
    roundRect(g, 14, 16, W - 22, H - 24, 34);
    g.fillStyle = 'rgba(43, 42, 76, 0.22)';
    g.fill();
    roundRect(g, 6, 6, W - 22, H - 24, 34);
    g.fillStyle = 'rgba(255, 255, 255, 0.95)';
    g.fill();
    g.lineWidth = 4;
    g.strokeStyle = INK;
    g.stroke();
    g.textBaseline = 'middle';
    this.paintHeader(g);
    if (this.page === 'debug') this.paintDebug(g);
    else this.paintTranscript(g);
    this.paintCaption(g);
    this.paintStatus(g);
    this.paintButtons(g);
    g.restore();
    this.surface.commit();
  }

  private paintHeader(g: CanvasRenderingContext2D): void {
    g.font = font(30, 700);
    g.fillStyle = INK;
    g.fillText(this.page === 'debug' ? '笔记本 · 调试' : '笔记本', PAD, 46);
    const c = this.connection;
    const [text, color] =
      !c ? ['离线', '#9a98b5']
      : c.kind === 'open' ? ['已连接', '#3aa77a']
      : c.kind === 'connecting' ? ['正在连接…', '#e0a43a']
      : [`连接断开，${this.shown.retry} 秒后重试`, '#d0605e'];
    g.font = font(24);
    const w = g.measureText(text).width;
    const x = W - PAD - w;
    g.fillText(text, x, 47);
    g.beginPath();
    g.arc(x - 18, 46, 8, 0, Math.PI * 2);
    g.fillStyle = color;
    g.fill();
    g.lineWidth = 2;
    g.strokeStyle = INK;
    g.stroke();
    g.beginPath();
    g.moveTo(PAD, 76);
    g.lineTo(W - PAD - 8, 76);
    g.strokeStyle = 'rgba(43, 42, 76, 0.18)';
    g.lineWidth = 2;
    g.stroke();
  }

  private paintTranscript(g: CanvasRenderingContext2D): void {
    const bottom = CAPTION_Y - 30;
    // ruled lines, as in the 2D notebook
    g.strokeStyle = 'rgba(57, 197, 187, 0.22)';
    g.lineWidth = 1.5;
    for (let y = TOP + LINE_H; y < bottom; y += LINE_H) {
      g.beginPath();
      g.moveTo(PAD, y + 0.5);
      g.lineTo(W - PAD - 8, y + 0.5);
      g.stroke();
    }
    const list = this.entries.slice(-SHOW_ENTRIES);
    if (!list.length) {
      g.font = font(TEXT_PX);
      g.fillStyle = 'rgba(43, 42, 76, 0.55)';
      g.fillText('还没有人说话。捏住她就能对她说话。', PAD, TOP + LINE_H / 2);
      return;
    }
    // newest at the bottom; older lines fill upward while they fit
    let y = bottom;
    for (let i = list.length - 1; i >= 0; i--) {
      const e = list[i];
      const laid = this.layout(g, e);
      const rows = laid.rest ? 2 : 1;
      y -= rows * LINE_H;
      if (y < TOP) break;
      this.paintEntry(g, e, laid, y);
    }
  }

  /** Name (coloured), microphone mark, addressees, then the text. */
  private prefix(g: CanvasRenderingContext2D, e: TranscriptEntry, x: number, cy: number, draw: boolean): number {
    if (e.kind === 'note') return x;
    const accent = e.kind === 'user' ? YOU : (e.color ?? characterStyle(e.who).color);
    if (draw) {
      g.beginPath();
      g.arc(x + 6, cy, 6, 0, Math.PI * 2);
      g.fillStyle = accent;
      g.fill();
      g.lineWidth = 2;
      g.strokeStyle = INK;
      g.stroke();
    }
    x += 20;
    g.font = font(TEXT_PX, 700);
    if (draw) {
      g.fillStyle = mixColor(accent, INK, 0.42);
      g.fillText(e.name, x, cy);
    }
    x += g.measureText(e.name).width + 10;
    if (e.voice) {
      if (draw) drawMic(g, x, cy, YOU);
      x += 26;
    }
    if (e.to?.length) {
      const to = `→ ${e.to.map(shortName).join('、')}`;
      g.font = font(TEXT_PX - 2, 700);
      if (draw) {
        g.fillStyle = YOU;
        g.fillText(to, x, cy);
      }
      x += g.measureText(to).width + 10;
    }
    return x;
  }

  private layout(g: CanvasRenderingContext2D, e: TranscriptEntry): Laid {
    const hit = this.laid.get(e);
    if (hit) return hit;
    const maxW = W - 2 * PAD - 8;
    let laid: Laid;
    if (e.kind === 'note') {
      g.font = font(TEXT_PX - 3);
      laid = { first: fit(g, Array.from(e.text), maxW), rest: '' };
    } else {
      const x0 = this.prefix(g, e, PAD, 0, false);
      g.font = font(TEXT_PX);
      const chars = Array.from(e.text);
      // the first line after the name, the rest below it (one more line at most)
      let i = 0;
      let x = x0;
      while (i < chars.length && x + charWidth(g, chars[i]) <= W - PAD - 8) x += charWidth(g, chars[i++]);
      const rest = chars.slice(i);
      const lines = breakLines(g, rest, maxW - 20);
      const second = lines.length ? rest.slice(lines[0], lines.length > 2 ? rest.length : lines[1]) : [];
      laid = { first: chars.slice(0, i).join(''), rest: second.length ? fit(g, second, maxW - 20) : '' };
    }
    this.laid.set(e, laid);
    return laid;
  }

  private paintEntry(g: CanvasRenderingContext2D, e: TranscriptEntry, laid: Laid, y: number): void {
    const cy = y + LINE_H / 2 + 1;
    if (e.kind === 'note') {
      g.font = font(TEXT_PX - 3);
      g.fillStyle = 'rgba(43, 42, 76, 0.6)';
      g.textAlign = 'center';
      g.fillText(laid.first, W / 2, cy);
      g.textAlign = 'start';
      return;
    }
    const x = this.prefix(g, e, PAD, cy, true);
    g.font = font(TEXT_PX);
    g.fillStyle = INK;
    g.fillText(laid.first, x, cy);
    if (laid.rest) g.fillText(laid.rest, PAD + 20, cy + LINE_H);
  }

  private paintDebug(g: CanvasRenderingContext2D): void {
    const s = this.telemetry.snapshot();
    const fb = s.framebuffer ? `${s.framebuffer[0]}×${s.framebuffer[1]}` : '?';
    const rows = [
      `帧率 ${s.fps} fps · p50 ${s.p50} ms · p95 ${s.p95} ms · 最慢 ${s.max} ms`,
      `draw calls ${s.calls} · 三角形 ${(s.triangles / 1000).toFixed(1)}k`,
      `帧缓冲 ${fb} · scale ${s.scale}（原生 ${s.nativeScale ?? '?'}）`,
      `特性 ${s.features.join(', ') || '?'}`,
      `输入 ${s.inputs.join('  ') || '无'}`,
      `音频 ${s.audio} · 画质 ${s.quality} · 画布 ${s.canvas}`,
    ];
    g.font = font(23);
    g.fillStyle = INK;
    let y = TOP + LINE_H / 2;
    for (const r of rows) {
      g.fillText(fit(g, Array.from(r), W - 2 * PAD - 8), PAD, y);
      y += LINE_H + 4;
    }
  }

  private paintCaption(g: CanvasRenderingContext2D): void {
    const c = this.caption;
    g.beginPath();
    g.moveTo(PAD, CAPTION_Y - 24);
    g.lineTo(W - PAD - 8, CAPTION_Y - 24);
    g.strokeStyle = 'rgba(43, 42, 76, 0.18)';
    g.lineWidth = 2;
    g.stroke();
    if (!c) return;
    const text =
      c.kind === 'listening' ? '正在听…'
      : c.kind === 'interim' ? `「${c.text}」`
      : c.kind === 'sent' ? `已发送：${c.text}`
      : c.text;
    g.font = font(TEXT_PX, c.kind === 'error' ? 700 : 400);
    g.fillStyle = c.kind === 'error' ? '#b23a48' : c.kind === 'sent' ? 'rgba(43, 42, 76, 0.7)' : YOU;
    // a long interim keeps its end in view
    const chars = Array.from(text);
    const maxW = W - 2 * PAD - 8;
    g.fillText(c.kind === 'interim' ? fitEnd(g, chars, maxW) : fit(g, chars, maxW), PAD, CAPTION_Y);
  }

  private paintStatus(g: CanvasRenderingContext2D): void {
    const { media, presence } = this.ctx;
    const talking = media.talkingTo;
    const left =
      talking ? `正在对${shortName(talking)}说…`
      : presence.facing ? `正对着${shortName(presence.facing)}`
      : '';
    const right =
      !media.voiceEnabled ? '语音没有配置'
      : media.handsFree ? '免提收音中'
      : media.micState === 'listening' ? '麦克风在听'
      : media.micState === 'starting' ? '麦克风准备中…'
      : '捏住她说话';
    g.font = font(24, 700);
    g.fillStyle = talking ? YOU : INK;
    if (left) g.fillText(left, PAD, STATUS_Y);
    g.font = font(24);
    g.fillStyle = 'rgba(43, 42, 76, 0.62)';
    g.textAlign = 'right';
    g.fillText(right, W - PAD - 8, STATUS_Y);
    g.textAlign = 'start';
  }

  private paintButtons(g: CanvasRenderingContext2D): void {
    const { media, debug } = this.ctx;
    const audioLabel = !media.audioOn ? '声音 关' : this.audioStalled ? '声音 恢复' : '声音 开';
    const defs: [ButtonId, string, boolean, boolean][] = [
      ['audio', audioLabel, media.audioOn, false],
      ['handsfree', media.handsFree ? '免提 开' : '免提 关', media.handsFree, !media.voiceEnabled],
      ['recentre', '回到起点', false, false],
      ['exit', '退出 VR', false, false],
    ];
    if (debug) defs.push(['debug', this.page === 'debug' ? '对话' : '调试', this.page === 'debug', false]);
    if (this.telemetry.reloadPending) defs.push(['reload', '刷新', true, false]);
    const gap = 14;
    const w = (W - 2 * PAD - 8 - gap * (defs.length - 1)) / defs.length;
    this.buttons = defs.map(([id, label, on, disabled], i) => ({ id, label, on, disabled, x: PAD + i * (w + gap), y: BUTTONS_Y, w, h: BUTTON_H }));
    g.font = font(27, 700);
    g.textAlign = 'center';
    for (const b of this.buttons) {
      const pressed = this.pressed === b.id && this.pressedInside;
      const lit = this.hover === b.id || pressed;
      const dx = pressed ? 4 : 0;
      roundRect(g, b.x + 5, b.y + 6, b.w, b.h, 18);
      g.fillStyle = b.id === 'reload' ? '#f2c94c' : 'rgba(116, 113, 201, 0.55)';
      g.fill();
      roundRect(g, b.x + dx, b.y + dx, b.w, b.h, 18);
      g.fillStyle = b.disabled ? '#f1f0f5' : b.on ? '#e7e6fb' : lit ? '#f4f3ff' : '#ffffff';
      if (lit && !b.disabled) g.fillStyle = b.on ? '#d9d7fa' : '#ecebff';
      g.fill();
      g.lineWidth = lit ? 4.5 : 3;
      g.strokeStyle = b.disabled ? 'rgba(43, 42, 76, 0.35)' : INK;
      g.stroke();
      g.fillStyle = b.disabled ? 'rgba(43, 42, 76, 0.4)' : INK;
      g.fillText(b.label, b.x + dx + b.w / 2, b.y + dx + b.h / 2 + 1);
    }
    g.textAlign = 'start';
  }
}

/** The text cut with an ellipsis to fit `maxW` in the current font. */
function fit(g: CanvasRenderingContext2D, chars: string[], maxW: number): string {
  let w = 0;
  for (const ch of chars) w += charWidth(g, ch);
  if (w <= maxW) return chars.join('');
  const ell = charWidth(g, '…');
  let i = 0;
  w = 0;
  while (i < chars.length && w + charWidth(g, chars[i]) + ell <= maxW) w += charWidth(g, chars[i++]);
  return `${chars.slice(0, i).join('')}…`;
}

/** Like `fit`, but keeps the end (live speech grows at the end). */
function fitEnd(g: CanvasRenderingContext2D, chars: string[], maxW: number): string {
  let w = 0;
  for (const ch of chars) w += charWidth(g, ch);
  if (w <= maxW) return chars.join('');
  const ell = charWidth(g, '…');
  let i = chars.length;
  w = 0;
  while (i > 0 && w + charWidth(g, chars[i - 1]) + ell <= maxW) w += charWidth(g, chars[--i]);
  return `…${chars.slice(i).join('')}`;
}

/** A small microphone mark (heard lines). */
function drawMic(g: CanvasRenderingContext2D, x: number, cy: number, color: string): void {
  g.save();
  g.strokeStyle = color;
  g.lineWidth = 2.6;
  g.lineCap = 'round';
  roundRect(g, x + 6, cy - 12, 9, 15, 4.5);
  g.stroke();
  g.beginPath();
  g.arc(x + 10.5, cy - 1, 8, 0, Math.PI);
  g.moveTo(x + 10.5, cy + 7);
  g.lineTo(x + 10.5, cy + 11);
  g.stroke();
  g.restore();
}
