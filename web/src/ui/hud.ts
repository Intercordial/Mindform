import { isoOffset, plotDate } from '../daylight';
import type { ConnectionState } from '../net/world-client';

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];

function partOfDay(h: number): string {
  if (h < 5) return '深夜';
  if (h < 8) return '清晨';
  if (h < 11) return '上午';
  if (h < 13) return '中午';
  if (h < 17) return '下午';
  if (h < 19) return '傍晚';
  if (h < 23) return '晚上';
  return '深夜';
}

/** Top bar: room name and local time on the left, connection on the right. */
export class Hud {
  private readonly title: HTMLElement;
  private readonly time: HTMLElement;
  private readonly note: HTMLElement;
  private readonly conn: HTMLButtonElement;
  private readonly connText: HTMLElement;
  private readonly watch: HTMLElement;
  private readonly watchText: HTMLElement;
  private state: ConnectionState = { kind: 'connecting', attempt: 0 };
  /** Server clock minus local clock, so the label follows the room's time. */
  private clockOffset = 0;
  private plotOffset: number | null = null; // minutes east of UTC of the focus plot (from the server's time)

  constructor(root: HTMLElement, private readonly onRetry: () => void) {
    root.insertAdjacentHTML(
      'beforeend',
      `<header class="hud">
        <div class="hud-room">
          <h1 class="hud-title"></h1>
          <p class="hud-time"></p>
          <p class="hud-note" hidden></p>
        </div>
        <div class="hud-right">
          <p class="hud-watch" role="status" hidden><span class="hud-watch-dot" aria-hidden="true"></span><span class="hud-watch-text">正在观察</span></p>
          <button class="hud-conn" type="button" data-kind="connecting" aria-live="polite">
            <span class="hud-conn-dot" aria-hidden="true"></span><span class="hud-conn-text">正在连接…</span>
          </button>
        </div>
      </header>`,
    );
    this.title = root.querySelector('.hud-title')!;
    this.time = root.querySelector('.hud-time')!;
    this.note = root.querySelector('.hud-note')!;
    this.conn = root.querySelector('.hud-conn')!;
    this.connText = root.querySelector('.hud-conn-text')!;
    this.watch = root.querySelector('.hud-watch')!;
    this.watchText = root.querySelector('.hud-watch-text')!;
    this.conn.addEventListener('click', () => {
      if (this.state.kind === 'waiting') this.onRetry();
    });
    this.renderTime();
    window.setInterval(() => {
      this.renderTime();
      if (this.state.kind === 'waiting') this.renderConn();
    }, 1000);
  }

  /** The "enter VR" button sits before the connection pill (hidden unless the browser can do immersive VR). */
  mountXR(button: HTMLButtonElement): void {
    this.conn.before(button);
  }

  setTitle(title: string): void {
    this.title.textContent = title;
    document.title = `${title} | Mindform`;
  }

  /** Server time (ISO, with the focus plot's UTC offset) when known, so the label matches the room's light: the
   * plot's time of day, not the viewer's. */
  setTime(iso?: string): void {
    const t = iso ? Date.parse(iso) : NaN;
    this.clockOffset = Number.isNaN(t) ? 0 : t - Date.now();
    this.plotOffset = iso && !Number.isNaN(t) ? isoOffset(iso) : null;
    this.renderTime();
  }

  /** One short line about the character models, or nothing when all is well. */
  setModels(s: { loading: string[]; placeholders: string[]; failed: string[] }): void {
    let text = '';
    let title = '';
    if (s.failed.length) {
      text = '有角色模型载入失败，详情见浏览器控制台';
      title = s.failed.join(', ');
    } else if (s.loading.length) {
      text = '正在载入角色模型…';
    } else if (s.placeholders.length) {
      text = '角色模型还没放进来，暂时用占位模型代替';
      title = `把模型放到 assets/models/{${s.placeholders.join(',')}}.vrm`;
    }
    this.note.hidden = !text;
    this.note.textContent = text;
    this.note.title = title;
  }

  /** Continuous observation indicator; `source` is known only in the window that sends the frames. */
  setWatching(on: boolean, source: 'camera' | 'screen' | null): void {
    this.watch.hidden = !on;
    const what = source === 'camera' ? '摄像头' : source === 'screen' ? '屏幕' : '';
    this.watchText.textContent = what ? `正在观察 · ${what}` : '正在观察';
    this.watch.title = '心智体每 30 秒会看到一帧画面';
  }

  setConnection(s: ConnectionState): void {
    this.state = s;
    this.renderConn();
  }

  private renderConn(): void {
    const s = this.state;
    this.conn.dataset.kind = s.kind;
    this.conn.disabled = s.kind !== 'waiting';
    if (s.kind === 'open') this.connText.textContent = '已连接';
    else if (s.kind === 'connecting') this.connText.textContent = s.attempt > 0 ? '重新连接中…' : '正在连接…';
    else {
      const secs = Math.max(1, Math.ceil((s.retryAt - Date.now()) / 1000));
      this.connText.textContent = `连接断开，${secs} 秒后重试`;
      this.conn.title = '点一下立即重试';
    }
  }

  private renderTime(): void {
    const d = plotDate(this.plotOffset, Date.now() + this.clockOffset);
    const hh = d.getHours();
    const mm = String(d.getMinutes()).padStart(2, '0');
    this.time.textContent = `${WEEKDAYS[d.getDay()]} ${partOfDay(hh)} ${hh}:${mm}`;
  }
}
