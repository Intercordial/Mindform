import * as THREE from 'three';
import type { AgentStatus } from '../protocol';
import type { Avatar } from './avatar';
import { revealedCount, type SpeechTiming } from './speech';
import './overlay.css';

export interface OverlayStyle {
  name: string;
  color: string;
}

/**
 * Receives everything an overlay shows, so another renderer can show the same
 * (the 3D labels while immersed). `setMirror` replays the current state first.
 */
export interface OverlayMirror {
  /** A bubble starts (`text` already cut to the bubble length; `now` on the performance.now() clock). */
  say(text: string, timing: SpeechTiming, now: number): void;
  status(status: AgentStatus): void;
  /** The tone of the coming line (null: neutral). */
  tone(tone: string | null): void;
  /** The character is in another area than the one being viewed. */
  away(away: boolean): void;
}

const STATUS_LABEL: Record<AgentStatus, string> = {
  idle: '',
  thinking: '思考中',
  speaking: '说话中',
  sleeping: '睡着了',
  working: '用电脑',
};

/** A bubble shows at most this many characters (long speech is cut; the transcript has it all). */
const MAX_BUBBLE_CHARS = 280;

const LAPTOP_SVG =
  '<svg viewBox="0 0 20 14" aria-hidden="true"><rect x="3" y="1" width="14" height="9" rx="1.5"/><path d="M1 12.5h18"/><circle class="blink" cx="10" cy="5.5" r="1.3"/></svg>';

/**
 * DOM overlay for one avatar: a name tag with status indicator and a speech
 * bubble anchored above the head. Independent of the room; the desktop pet
 * can use it with a single avatar.
 */
export class AvatarOverlay {
  readonly el: HTMLDivElement;
  private readonly tag: HTMLDivElement;
  private readonly statusEl: HTMLSpanElement;
  private readonly bubble: HTMLDivElement;
  private readonly shownEl: HTMLSpanElement;
  private readonly restEl: HTMLSpanElement;
  private readonly leader: HTMLDivElement;
  private avatar: Avatar | null = null;
  private status: AgentStatus = 'idle';
  private tone: string | null = null;
  private away = false;
  private mirror: OverlayMirror | null = null;
  private speech: { chars: string[]; timing: SpeechTiming; start: number; shown: number } | null = null;
  private hideAt = 0;

  // layout state (pixels)
  sx = 0;
  sy = 0;
  onScreen = false;
  bubbleW = 0;
  bubbleH = 0;
  tagH = 0;
  /** Extra upward shift applied by the layer to avoid overlapping bubbles. */
  lift = 0;
  private readonly anchor = new THREE.Vector3();

  constructor(
    parent: HTMLElement,
    readonly style: OverlayStyle,
  ) {
    this.el = document.createElement('div');
    this.el.className = 'mf-avatar';
    this.el.style.setProperty('--accent', style.color);
    this.el.innerHTML = `
      <div class="mf-bubble" hidden><div class="mf-bubble-body"><p class="mf-bubble-text"><span class="mf-shown"></span><span class="mf-rest" aria-hidden="true"></span></p><div class="mf-bubble-tail"></div></div></div>
      <div class="mf-leader" hidden></div>
      <div class="mf-tag"><span class="mf-tag-name"></span><span class="mf-ai" hidden>AI</span><span class="mf-status" data-status="idle"></span></div>`;
    this.tag = this.el.querySelector('.mf-tag')!;
    this.statusEl = this.el.querySelector('.mf-status')!;
    this.bubble = this.el.querySelector('.mf-bubble')!;
    this.shownEl = this.el.querySelector('.mf-shown')!;
    this.restEl = this.el.querySelector('.mf-rest')!;
    this.leader = this.el.querySelector('.mf-leader')!;
    this.el.querySelector('.mf-tag-name')!.textContent = style.name;
    this.el.setAttribute('aria-label', style.name);
    parent.appendChild(this.el);
    this.tagH = this.tag.offsetHeight || 26;
  }

  attach(avatar: Avatar | null): void {
    this.avatar = avatar;
  }

  /** Not drawn now (in a plot out of view): the tag and bubble stay hidden. */
  hidden = false;

  setName(name: string): void {
    this.el.querySelector('.mf-tag-name')!.textContent = name;
    this.el.setAttribute('aria-label', name);
    this.tagH = this.tag.offsetHeight || this.tagH;
  }

  /**
   * The "AI" mark of a certified agent, with its operator ([X-7]); null: a
   * person (or an agent whose certificate did not verify).
   */
  setAgent(agent: { operator: string; operator_name?: string } | null): void {
    const mark = this.el.querySelector('.mf-ai') as HTMLElement;
    mark.hidden = !agent;
    const who = agent ? agent.operator_name || `${agent.operator.slice(0, 8)}…` : '';
    mark.title = agent ? `AI · 由 ${who} 运行` : '';
    mark.setAttribute('aria-label', agent ? `AI，由 ${who} 运行` : '');
    this.tagH = this.tag.offsetHeight || this.tagH;
  }

  get bubbleVisible(): boolean {
    return !this.bubble.hidden;
  }

  /** Mirror what this overlay shows into `m` (null detaches); the current state is replayed at once. */
  setMirror(m: OverlayMirror | null): void {
    this.mirror = m;
    if (!m) return;
    m.status(this.status);
    m.tone(this.tone);
    m.away(this.away);
    if (this.speech && !this.bubble.hidden) m.say(this.speech.chars.join(''), this.speech.timing, this.speech.start);
  }

  /** The look of the next bubbles (styled in ui/tones.css); neutral or none clears it. */
  setTone(tone: string | null | undefined): void {
    const t = tone && tone !== 'neutral' ? tone : null;
    if (t) this.el.dataset.tone = t;
    else delete this.el.dataset.tone;
    if (t === this.tone) return;
    this.tone = t;
    this.mirror?.tone(t);
  }

  /** Fade the tag: the character is in another area than the one being viewed. */
  setAway(away: boolean): void {
    if (away) this.el.dataset.away = 'true';
    else delete this.el.dataset.away;
    if (away === this.away) return;
    this.away = away;
    this.mirror?.away(away);
  }

  /** Show a speech bubble that types out in step with the avatar's mouth. */
  say(text: string, timing: SpeechTiming, now = performance.now()): void {
    let chars = Array.from(text);
    if (chars.length > MAX_BUBBLE_CHARS) {
      chars = chars.slice(0, MAX_BUBBLE_CHARS - 1);
      chars.push('…');
      text = chars.join('');
    }
    this.speech = { chars, timing, start: now, shown: -1 };
    this.hideAt = now + timing.totalMs;
    this.bubble.hidden = false;
    this.bubble.classList.remove('leaving');
    this.bubble.classList.toggle('long', text.length > 70);
    // the unrevealed rest is laid out invisibly, so the bubble keeps its final size
    this.shownEl.textContent = '';
    this.restEl.textContent = text;
    this.measure();
    this.mirror?.say(text, timing, now);
  }

  setStatus(status: AgentStatus): void {
    if (status === this.status) return;
    this.status = status;
    this.mirror?.status(status);
    this.statusEl.dataset.status = status;
    const label = STATUS_LABEL[status];
    this.statusEl.title = label;
    this.statusEl.setAttribute('aria-label', label);
    switch (status) {
      case 'thinking':
        this.statusEl.innerHTML = '<i></i><i></i><i></i>';
        break;
      case 'speaking':
        this.statusEl.innerHTML = '<b></b><b></b><b></b>';
        break;
      case 'sleeping':
        this.statusEl.innerHTML = '<em>z</em><em>z</em><em>z</em>';
        break;
      case 'working':
        this.statusEl.innerHTML = LAPTOP_SVG;
        break;
      default:
        this.statusEl.innerHTML = '';
    }
    this.tagH = this.tag.offsetHeight || this.tagH;
  }

  private measure(): void {
    this.bubbleW = this.bubble.offsetWidth;
    this.bubbleH = this.bubble.offsetHeight;
  }

  /** Advance typewriter / auto-hide. */
  tick(now: number): void {
    if (!this.speech || this.bubble.hidden) return;
    const { chars, timing, start } = this.speech;
    const n = Math.min(chars.length, revealedCount(chars, timing.charMs, now - start) + 1);
    if (n !== this.speech.shown) {
      this.speech.shown = n;
      this.shownEl.textContent = chars.slice(0, n).join('');
      this.restEl.textContent = chars.slice(n).join('');
    }
    if (now > this.hideAt - 320 && !this.bubble.classList.contains('leaving')) this.bubble.classList.add('leaving');
    if (now > this.hideAt) {
      this.bubble.hidden = true;
      this.leader.hidden = true;
      this.speech = null;
    }
  }

  /** Project the head anchor to screen space. */
  project(camera: THREE.Camera, width: number, height: number): void {
    if (!this.avatar || this.hidden) {
      this.onScreen = false;
      return;
    }
    this.avatar.getHeadAnchor(this.anchor, 0.2);
    const v = this.anchor.project(camera);
    this.onScreen = v.z < 1 && v.z > -1;
    this.sx = (v.x * 0.5 + 0.5) * width;
    this.sy = (-v.y * 0.5 + 0.5) * height;
  }

  /** Write positions to the DOM. */
  place(width: number): void {
    this.el.style.visibility = this.onScreen ? '' : 'hidden';
    if (!this.onScreen) return;
    const x = Math.round(this.sx);
    const y = Math.round(this.sy);
    this.tag.style.transform = `translate(${x}px, ${y}px) translate(-50%, -100%)`;
    if (!this.bubble.hidden) {
      const margin = 12;
      const half = this.bubbleW / 2;
      const bx = Math.min(Math.max(x, margin + half), width - margin - half);
      // keep the bubble on screen; near the top edge it may overlap the head instead
      const by = Math.max(margin + this.bubbleH, y - this.tagH - 14 - this.lift);
      this.bubble.style.transform = `translate(${Math.round(bx - half)}px, ${Math.round(by - this.bubbleH)}px)`;
      const tailX = Math.min(Math.max(x - (bx - half), 22), this.bubbleW - 22);
      this.bubble.style.setProperty('--tail-x', `${tailX}px`);
      if (this.lift > 1) {
        this.leader.hidden = false;
        this.leader.style.transform = `translate(${x - 1}px, ${by}px)`;
        this.leader.style.height = `${this.lift}px`;
      } else this.leader.hidden = true;
    }
  }

  dispose(): void {
    this.el.remove();
  }
}

/** Positions a set of overlays each frame and keeps their bubbles from overlapping. */
export class OverlayLayer {
  readonly overlays = new Set<AvatarOverlay>();
  /** Scratch lists reused every frame. */
  private readonly list: AvatarOverlay[] = [];
  private readonly vis: AvatarOverlay[] = [];

  constructor(readonly root: HTMLElement) {
    root.classList.add('mf-overlay');
  }

  update(camera: THREE.Camera, width: number, height: number, now = performance.now()): void {
    const list = this.list;
    const vis = this.vis;
    list.length = 0;
    vis.length = 0;
    for (const o of this.overlays) {
      list.push(o);
      o.tick(now);
      o.project(camera, width, height);
      o.lift = 0;
      if (o.onScreen && o.bubbleVisible) vis.push(o);
    }
    // resolve overlaps between visible bubbles: push the higher one further up
    // (pairs far apart horizontally are skipped first; stop early once nothing moves)
    for (let iter = 0; iter < 4 && vis.length > 1; iter++) {
      let moved = false;
      for (let i = 0; i < vis.length; i++) {
        for (let j = i + 1; j < vis.length; j++) {
          const a = vis[i];
          const b = vis[j];
          const ax = a.sx - a.bubbleW / 2;
          const bx = b.sx - b.bubbleW / 2;
          const overlapX = Math.min(ax + a.bubbleW, bx + b.bubbleW) - Math.max(ax, bx);
          if (overlapX <= 0) continue;
          const aBottom = a.sy - a.tagH - 14 - a.lift;
          const bBottom = b.sy - b.tagH - 14 - b.lift;
          const aTop = aBottom - a.bubbleH;
          const bTop = bBottom - b.bubbleH;
          const overlapY = Math.min(aBottom, bBottom) - Math.max(aTop, bTop);
          if (overlapY <= -6) continue;
          // move whichever bubble is already higher
          const up = aTop < bTop ? a : b;
          up.lift += overlapY + 8;
          moved = true;
        }
      }
      if (!moved) break;
    }
    for (const o of list) o.place(width);
  }
}
