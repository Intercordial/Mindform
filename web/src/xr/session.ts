import { xrFramebufferScale } from '../world/quality';
import type { XRContext } from './types';

export interface SessionHooks {
  /** Inside the button's click (user gesture), before requestSession: audio on, microphone warm. */
  prepare(): Promise<void>;
  onStart(session: XRSession): void;
  onEnd(): void;
}

type ButtonState = 'idle' | 'preparing' | 'ready' | 'starting' | 'presenting' | 'error' | 'unavailable';

const LABELS: Record<ButtonState, string> = {
  idle: '进入 VR',
  preparing: '正在准备声音和麦克风…',
  ready: '准备好了，再点一次进入',
  starting: '正在进入 VR…',
  presenting: '退出 VR',
  error: '没能进入 VR',
  unavailable: 'VR 不可用',
};

/** Goggles: a small inline icon in the HUD pill's ink. */
const ICON = `<svg class="hud-xr-icon" viewBox="0 0 24 16" aria-hidden="true"><path d="M3 2.5h18a1.5 1.5 0 0 1 1.5 1.5v7a1.5 1.5 0 0 1-1.5 1.5h-4.2l-2.6-3.2a2.8 2.8 0 0 0-4.4 0L7.2 12.5H3A1.5 1.5 0 0 1 1.5 11V4A1.5 1.5 0 0 1 3 2.5Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><circle cx="7.5" cy="7" r="1.6" fill="currentColor"/><circle cx="16.5" cy="7" r="1.6" fill="currentColor"/></svg>`;

/**
 * Immersive-session control: feature detection, the "enter VR" button, the
 * session request and the start/end lifecycle (docs/design/XR.md §2).
 *
 * The button stays hidden unless the browser can do `immersive-vr` (with
 * `?debug=1` it shows disabled as "VR 不可用", so the check itself is visible).
 * `requestSession` needs a live user activation, so nothing is awaited before
 * it: when the microphone is not open yet (its permission prompt), the first
 * click only prepares the media and asks for a second click; without voice
 * input one click turns the sound on and enters. Every entry is prepared
 * afresh: the media side closes the warm microphone when a session ends, or
 * when no session followed the preparation for a while.
 */
export class XRSessionControl {
  readonly button: HTMLButtonElement;
  private readonly label: HTMLElement;
  private state: ButtonState = 'idle';
  /** `sessionstart` seen (three also fires `sessionend` for a session that never started). */
  private started = false;
  private errorTimer = 0;

  constructor(
    private readonly ctx: XRContext,
    private readonly hooks: SessionHooks,
  ) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'hud-xr';
    b.hidden = true;
    b.innerHTML = `${ICON}<span class="hud-xr-text"></span>`;
    this.button = b;
    this.label = b.querySelector('.hud-xr-text')!;
    this.render();
    b.addEventListener('click', () => this.onClick());
    const xr = ctx.renderer.xr;
    xr.setReferenceSpaceType('local-floor');
    xr.addEventListener('sessionstart', () => {
      const session = xr.getSession();
      if (!session) return;
      this.started = true;
      this.setState('presenting');
      try {
        this.hooks.onStart(session);
      } catch (err) {
        console.error('[xr] session start failed:', err);
      }
    });
    xr.addEventListener('sessionend', () => {
      const was = this.started;
      this.started = false;
      if (this.state === 'presenting' || this.state === 'starting') this.setState('idle');
      if (!was) return;
      try {
        this.hooks.onEnd();
      } catch (err) {
        console.error('[xr] session end failed:', err);
      }
    });
    // the preparation lapsed (the warm microphone was closed again): the next click prepares again
    ctx.media.onChange(() => {
      if (this.state === 'ready' && !ctx.media.immersiveReady) this.setState('idle');
    });
    void this.detect();
    navigator.xr?.addEventListener('devicechange', () => void this.detect());
  }

  /** End the session (no-op when not presenting). */
  async end(): Promise<void> {
    await this.ctx.renderer.xr.getSession()?.end();
  }

  private async detect(): Promise<void> {
    let ok = false;
    let why = '这个浏览器没有 WebXR';
    try {
      if (navigator.xr) {
        ok = await navigator.xr.isSessionSupported('immersive-vr');
        why = ok ? '' : '这台设备不支持沉浸式 VR';
      }
    } catch (err) {
      why = `检测失败：${(err as Error).message ?? err}`;
    }
    if (ok) {
      if (this.state === 'unavailable') this.setState('idle');
      this.button.hidden = false;
    } else if (this.ctx.debug) {
      this.setState('unavailable');
      this.button.hidden = false;
      this.button.title = why;
    } else {
      this.button.hidden = true;
    }
  }

  private onClick(): void {
    if (this.ctx.renderer.xr.isPresenting) {
      void this.end();
      return;
    }
    if (this.state === 'preparing' || this.state === 'starting' || this.state === 'unavailable') return;
    // ready after a preparation, even one whose permission was refused (this click enters); not after a session or once the warm microphone closed
    if (!this.ctx.media.immersiveReady) {
      if (!this.ctx.media.voiceEnabled) {
        // only audio to start (no prompt to wait for): it starts synchronously inside this click, and so does the session
        this.hooks.prepare().catch((err) => console.warn('[xr] preparing audio failed:', err));
        this.request();
        return;
      }
      // audio and the microphone first (may show a permission prompt), then a second click enters
      this.setState('preparing');
      this.hooks
        .prepare()
        .catch((err) => console.warn('[xr] preparing audio/microphone failed:', err))
        .finally(() => this.setState('ready'));
      return;
    }
    this.request();
  }

  /** Called synchronously from the click: the user activation must still be valid. */
  private request(): void {
    const xr = navigator.xr;
    if (!xr) return;
    const params = this.ctx.params;
    const features = ['local-floor', ...(params.get('hands') === '1' ? ['hand-tracking'] : [])];
    this.setState('starting');
    let pending: Promise<XRSession>;
    try {
      pending = xr.requestSession('immersive-vr', { optionalFeatures: features });
    } catch (err) {
      this.fail('requestSession', err);
      return;
    }
    pending.then(
      async (session) => {
        const renderer = this.ctx.renderer;
        // only before the session is set (visionOS ignores > 1; < 1 saves fill rate)
        renderer.xr.setFramebufferScaleFactor(xrFramebufferScale(params.get('xrscale')));
        try {
          await renderer.xr.setSession(session);
        } catch (err) {
          // e.g. no local-floor reference space: leave cleanly
          session.end().catch(() => undefined);
          this.fail('setSession', err);
        }
      },
      (err) => this.fail('requestSession', err),
    );
  }

  private fail(step: string, err: unknown): void {
    console.warn(`[xr] ${step} failed:`, err);
    this.button.title = `${step}: ${(err as Error)?.message ?? err}`;
    this.setState('error');
    window.clearTimeout(this.errorTimer);
    this.errorTimer = window.setTimeout(() => {
      if (this.state === 'error') this.setState('idle');
    }, 3500);
  }

  private setState(s: ButtonState): void {
    this.state = s;
    this.render();
  }

  private render(): void {
    const s = this.state;
    this.button.dataset.state = s;
    this.label.textContent = LABELS[s];
    this.button.disabled = s === 'unavailable' || s === 'preparing' || s === 'starting';
    if (s !== 'error' && s !== 'unavailable') this.button.title = s === 'idle' ? '戴上头显，走进这个世界' : '';
  }
}
