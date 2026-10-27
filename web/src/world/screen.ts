import * as THREE from 'three';
import { plotDate } from '../daylight';

export interface ScreenState {
  on?: boolean;
  title?: string;
  text?: string;
}

const W = 640;
const H = 400;
const FONT = '"LXGW WenKai", "PingFang SC", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif';

/** The computer monitor: a canvas texture showing a little terminal window with object-state text. */
export class ComputerScreen {
  readonly texture: THREE.CanvasTexture;
  private readonly canvas = document.createElement('canvas');
  private readonly g: CanvasRenderingContext2D;
  private state: ScreenState = { on: true, title: 'terminal', text: '' };
  private cursorOn = true;
  private acc = 0;
  private utcOffset: number | null = null; // the plot's: its taskbar clock says the plot's time

  constructor() {
    this.canvas.width = W;
    this.canvas.height = H;
    this.g = this.canvas.getContext('2d')!;
    this.texture = new THREE.CanvasTexture(this.canvas);
    this.texture.colorSpace = THREE.SRGBColorSpace;
    this.texture.anisotropy = 4;
    this.draw();
    // redraw once the bundled CJK font is available
    document.fonts?.ready.then(() => this.draw());
  }

  setUtcOffset(minutes: number | null): void {
    this.utcOffset = minutes;
    this.draw();
  }

  setState(s: Record<string, unknown>): void {
    const next: ScreenState = { ...this.state };
    if (typeof s.on === 'boolean') next.on = s.on;
    if (typeof s.title === 'string') next.title = s.title;
    const text = s.text ?? s.screen;
    if (typeof text === 'string') next.text = text;
    this.state = next;
    this.draw();
  }

  update(dt: number): void {
    this.acc += dt;
    if (this.acc > 0.55) {
      this.acc = 0;
      this.cursorOn = !this.cursorOn;
      if (this.state.on) this.draw();
    }
  }

  private draw(): void {
    const g = this.g;
    if (!this.state.on) {
      g.fillStyle = '#101218';
      g.fillRect(0, 0, W, H);
      this.texture.needsUpdate = true;
      return;
    }
    // wallpaper
    const bg = g.createLinearGradient(0, 0, W, H);
    bg.addColorStop(0, '#1f3f52');
    bg.addColorStop(0.6, '#2a6f73');
    bg.addColorStop(1, '#39c5bb');
    g.fillStyle = bg;
    g.fillRect(0, 0, W, H);
    g.fillStyle = 'rgba(255,255,255,0.08)';
    for (let i = 0; i < 6; i++) {
      g.beginPath();
      g.arc(560 - i * 30, 330 + i * 8, 140 - i * 18, 0, Math.PI * 2);
      g.fill();
    }
    // taskbar
    g.fillStyle = 'rgba(16,20,30,0.55)';
    g.fillRect(0, H - 30, W, 30);
    g.fillStyle = '#39c5bb';
    g.beginPath();
    g.arc(22, H - 15, 8, 0, Math.PI * 2);
    g.fill();
    const now = plotDate(this.utcOffset);
    g.fillStyle = '#e8f3f2';
    g.font = `18px ${FONT}`;
    g.textAlign = 'right';
    g.fillText(`${now.getHours()}:${String(now.getMinutes()).padStart(2, '0')}`, W - 14, H - 9);
    g.textAlign = 'left';

    // window
    const x = 34;
    const y = 26;
    const w = W - 68;
    const h = H - 86;
    g.fillStyle = 'rgba(0,0,0,0.25)';
    roundRect(g, x + 4, y + 6, w, h, 12);
    g.fill();
    g.fillStyle = '#f7fbfa';
    roundRect(g, x, y, w, h, 12);
    g.fill();
    g.fillStyle = '#e3efed';
    roundRect(g, x, y, w, 36, 12);
    g.fill();
    g.fillRect(x, y + 24, w, 12);
    ['#f09ab4', '#f2c94c', '#39c5bb'].forEach((c, i) => {
      g.fillStyle = c;
      g.beginPath();
      g.arc(x + 20 + i * 20, y + 18, 6, 0, Math.PI * 2);
      g.fill();
    });
    g.fillStyle = '#3e4a61';
    g.font = `bold 19px ${FONT}`;
    g.fillText(this.state.title || 'terminal', x + 86, y + 25);

    // text body, wrapped, newest lines at the bottom
    g.font = `22px ${FONT}`;
    const lines = wrap(g, this.state.text ?? '', w - 40);
    const lineH = 31;
    const maxLines = Math.floor((h - 60) / lineH);
    const shown = lines.slice(-maxLines);
    g.fillStyle = '#2b2a4c';
    shown.forEach((ln, i) => g.fillText(ln, x + 20, y + 72 + i * lineH));
    if (this.cursorOn) {
      const last = shown[shown.length - 1] ?? '';
      const cx = x + 20 + g.measureText(last).width + 4;
      const cy = y + 72 + Math.max(0, shown.length - 1) * lineH;
      g.fillStyle = '#39c5bb';
      g.fillRect(cx, cy - 19, 11, 24);
    }
    this.texture.needsUpdate = true;
  }
}

function roundRect(g: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number): void {
  g.beginPath();
  g.moveTo(x + r, y);
  g.arcTo(x + w, y, x + w, y + h, r);
  g.arcTo(x + w, y + h, x, y + h, r);
  g.arcTo(x, y + h, x, y, r);
  g.arcTo(x, y, x + w, y, r);
  g.closePath();
}

/** Character-level wrapping (works for CJK and Latin alike). */
function wrap(g: CanvasRenderingContext2D, text: string, maxW: number): string[] {
  const out: string[] = [];
  for (const para of text.split('\n')) {
    let line = '';
    for (const ch of Array.from(para)) {
      if (g.measureText(line + ch).width > maxW && line) {
        out.push(line);
        line = ch;
      } else line += ch;
    }
    out.push(line);
  }
  return out;
}
