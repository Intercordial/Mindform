import type { ClientMsg, VisionSource } from '../protocol';
import type { TranscriptEntry } from '../world/world-view';
import { ICONS } from './icons';
import { SpeechPlayer } from './speech-player';
import { CaptureCancelled, cancelOneShotCaptures, captureOnce, visionSupport, Watcher } from './vision';
import { VoiceInput, type VoiceMode, type VoiceState } from './voice-input';
import './media.css';

/** What the live caption under/over the input shows. */
export interface Caption {
  kind: 'listening' | 'interim' | 'sent' | 'error';
  text: string;
}

export interface WatchingState {
  on: boolean;
  /** This viewer is the one sending frames. */
  mine: boolean;
  source: VisionSource | null;
}

export interface MediaControlsOptions {
  variant: 'studio' | 'pet';
  /** HTTP base of the world server (for /voice/config). */
  httpBase: string;
  send(msg: ClientMsg): boolean;
  viewerName: () => string;
  onCaption(c: Caption | null): void;
  onTranscript?(e: TranscriptEntry): void;
  onWatching?(w: WatchingState): void;
  /** localStorage key to remember the audio choice (the pet, where autoplay is allowed). */
  rememberAudioKey?: string;
  /** A typed line that was accepted but could not be sent after all (connection lost meanwhile). */
  onUnsent?(text: string): void;
}

const SOURCE_LABEL: Record<VisionSource, string> = { camera: '摄像头', screen: '屏幕' };
/** The server accepts one glance per 3 s; don't offer the button faster than that. */
const GLANCE_COOLDOWN_MS = 3200;
/** How long to wait for the server's `watching: true` before giving up on observation. */
const WATCH_CONFIRM_MS = 5000;
/** Observation survives a short disconnection (paused); after this the source is released. */
const WATCH_DISCONNECT_GRACE_MS = 15_000;
/** Hands-free without headphones: drop phrases that overlapped her own voice by this margin (speaker echo). */
const ECHO_MARGIN_MS = 800;
/** localStorage: 'off' when the owner listens on speakers (default: headphones, so no echo and barge-in works). */
const HEADPHONES_KEY = 'mf.headphones';

/**
 * Microphone (push-to-talk and hands-free), speech audio toggle, "让她看看"
 * (one camera/screen frame) and "持续观察" (a frame every 30 s), for both the
 * studio page and the desktop pet. The mic button is separate so the page can
 * put it where it fits (the studio puts it in the composer).
 */
export class MediaControls {
  readonly player = new SpeechPlayer();
  readonly voice: VoiceInput;
  readonly micButton: HTMLButtonElement;
  /** Toolbar with the other controls (the pet's toolbar also holds the mic). */
  readonly el: HTMLDivElement;

  private readonly handsFreeBtn: HTMLButtonElement;
  private readonly audioBtn: HTMLButtonElement;
  private readonly glanceBtn: HTMLButtonElement;
  private readonly watchBtn: HTMLButtonElement;
  private readonly menu: HTMLDivElement;
  private readonly menuTitle: HTMLElement;
  private readonly watcher: Watcher;
  private menuPick: ((s: VisionSource) => void) | null = null;
  private watchOn = false;
  private watchConfirmTimer: number | undefined;
  private watchGraceTimer: number | undefined;
  /** Bumped when the page is hidden: a glance waiting for permission/picker is then dropped. */
  private glanceGen = 0;
  private connected = false;
  private glancing = false;
  private captionTimer: number | undefined;
  private captionHeld = false;
  /** Keeps what the owner says in order when a fresh frame has to be grabbed first. */
  private sendChain: Promise<void> = Promise.resolve();
  private chainLen = 0;
  /** Bumped on every connect and disconnect: queued lines only go out on the connection they were said on. */
  private connEpoch = 0;
  private headphonesOn = true;

  constructor(private readonly opts: MediaControlsOptions) {
    const pet = opts.variant === 'pet';
    // `?headphones=0|1` sets and remembers the setting
    const hp = new URLSearchParams(location.search).get('headphones');
    if (hp === '0' || hp === '1') store(HEADPHONES_KEY, hp === '1' ? 'on' : 'off');
    this.headphonesOn = load(HEADPHONES_KEY) !== 'off';
    const label = (text: string) => (pet ? '' : `<span class="mf-tool-label">${text}</span>`);
    this.micButton = document.createElement('button');
    this.micButton.type = 'button';
    this.micButton.className = 'mf-mic';
    this.micButton.dataset.state = 'idle';
    this.micButton.hidden = true;
    this.micButton.title = '按住说话，松开发送';
    this.micButton.setAttribute('aria-label', '按住说话');
    this.micButton.innerHTML = ICONS.mic;

    this.el = document.createElement('div');
    this.el.className = `mf-tools mf-tools--${opts.variant}`;
    this.el.setAttribute('role', 'toolbar');
    this.el.setAttribute('aria-label', '语音和画面');
    this.el.innerHTML = `
      <button type="button" class="mf-tool" data-tool="handsfree" aria-pressed="false" hidden title="免提：一直听，说完自动发送">${ICONS.handsfree}${label('免提')}</button>
      <button type="button" class="mf-tool" data-tool="audio" aria-pressed="false" title="播放她们的声音">${ICONS.speakerOff}${label('声音')}</button>
      <span class="mf-tool-wrap">
        <button type="button" class="mf-tool" data-tool="glance" aria-haspopup="menu" aria-expanded="false" title="让她看看：拍一张摄像头或屏幕的画面">${ICONS.eye}${label('让她看看')}</button>
        <button type="button" class="mf-tool" data-tool="watch" aria-pressed="false" aria-haspopup="menu" title="持续观察：每 30 秒给她看一眼">${ICONS.watch}${label('持续观察')}</button>
        <div class="mf-menu" role="menu" hidden>
          <p class="mf-menu-title"></p>
          <button type="button" role="menuitem" data-source="camera">${ICONS.camera}<span>摄像头</span></button>
          <button type="button" role="menuitem" data-source="screen">${ICONS.monitor}<span>屏幕</span></button>
        </div>
      </span>`;
    if (pet) this.el.prepend(this.micButton);
    const q = <T extends HTMLElement>(sel: string) => this.el.querySelector(sel) as T;
    this.handsFreeBtn = q('[data-tool="handsfree"]');
    this.audioBtn = q('[data-tool="audio"]');
    this.glanceBtn = q('[data-tool="glance"]');
    this.watchBtn = q('[data-tool="watch"]');
    this.menu = q('.mf-menu');
    this.menuTitle = q('.mf-menu-title');

    const support = visionSupport();
    (this.menu.querySelector('[data-source="camera"]') as HTMLElement).hidden = !support.camera;
    (this.menu.querySelector('[data-source="screen"]') as HTMLElement).hidden = !support.screen;
    if (!support.camera && !support.screen) {
      for (const b of [this.glanceBtn, this.watchBtn]) {
        b.disabled = true;
        b.title = '这个页面拿不到摄像头和屏幕（需要 https 或 localhost）';
      }
    }

    this.voice = new VoiceInput({
      configUrl: new URL('voice/config', opts.httpBase).href,
      onState: (s) => this.renderVoice(s),
      onInterim: (text) => this.caption(text ? { kind: 'interim', text } : this.voice.active ? { kind: 'listening', text: '' } : null),
      onFinal: (text, info) => this.sendVoice(text, info),
      onSpeechStart: (mode) => this.bargeIn(mode),
      onError: (msg) => this.flash({ kind: 'error', text: msg }, 4000),
      onConfig: (enabled) => {
        this.micButton.hidden = !enabled;
        this.handsFreeBtn.hidden = !enabled;
        if (!enabled) this.renderVoice('idle'); // VoiceInput already stopped the mic and hands-free
      },
    });
    this.watcher = new Watcher({
      sendFrame: (image) => this.opts.send({ type: 'watch_frame', image, source: this.watcher.source ?? undefined }),
      onEnded: () => this.stopWatch(true),
      onSendFailed: () => this.stopWatch(false, '连接断开，持续观察已停止'),
    });

    this.bindMic();
    this.handsFreeBtn.addEventListener('click', () => {
      const on = !this.voice.handsFreeOn;
      this.voice.setHandsFree(on);
      this.renderVoice(on ? 'starting' : 'idle');
    });
    this.audioBtn.addEventListener('click', () => void this.toggleAudio());
    this.glanceBtn.addEventListener('click', () =>
      this.toggleMenu(this.glanceBtn, '给她看哪个画面？', (s) => void this.glance(s)),
    );
    this.watchBtn.addEventListener('click', () => {
      if (this.watchOn) this.stopWatch(true);
      else this.toggleMenu(this.watchBtn, '持续观察哪个画面？每 30 秒一帧', (s) => void this.startWatch(s));
    });
    this.menu.addEventListener('click', (e) => {
      const b = (e.target as HTMLElement).closest<HTMLButtonElement>('[data-source]');
      if (!b) return;
      const pick = this.menuPick;
      this.closeMenu();
      pick?.(b.dataset.source as VisionSource);
    });
    document.addEventListener('pointerdown', (e) => {
      if (!this.menu.hidden && !(e.target as HTMLElement).closest('.mf-tool-wrap')) this.closeMenu();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !this.menu.hidden) {
        this.closeMenu();
        this.glanceBtn.focus();
      }
    });
    // capture ends when the owner leaves the page, including captures still waiting for permission
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'hidden') this.cancelCaptures('页面被隐藏，持续观察已停止');
    });
    window.addEventListener('pagehide', () => this.cancelCaptures('持续观察已关闭'));
  }

  /** The owner wears headphones (default): hands-free hears no echo of her, and talking over her interrupts her. */
  get headphones(): boolean {
    return this.headphonesOn;
  }

  set headphones(on: boolean) {
    this.headphonesOn = on;
    store(HEADPHONES_KEY, on ? 'on' : 'off');
  }

  /** Server `speech_cut`: the owner talked over this character (from any viewer); stop its speech here too. */
  speechCut(agent: string): void {
    this.player.stop(agent);
  }

  /** Fetch the voice config; restore a remembered audio choice where autoplay is allowed. */
  async init(): Promise<void> {
    if (this.opts.rememberAudioKey && load(this.opts.rememberAudioKey) === 'on') {
      if (await this.player.enable()) {
        this.opts.send({ type: 'audio_on', enabled: true });
        this.renderAudio();
      }
    }
    await this.voice.init();
  }

  /** After every (re)connect: the server forgets per-viewer state. */
  onOpen(): void {
    this.connected = true;
    this.connEpoch++;
    window.clearTimeout(this.watchGraceTimer);
    if (this.player.enabled) this.opts.send({ type: 'audio_on', enabled: true });
    if (this.watcher.running) {
      if (this.opts.send({ type: 'watch', enabled: true })) {
        this.armWatchConfirm(); // the server must confirm again, as on a fresh start
        this.watcher.resume();
      } else {
        this.stopWatch(false, '连接断开，持续观察已停止');
      }
    }
    if (!this.voice.enabled) void this.voice.init();
  }

  /** Connection state: observation pauses while disconnected and stops if that lasts. */
  setConnected(open: boolean): void {
    if (open || !this.connected) return; // reconnects are handled in onOpen (after `hello`)
    this.connected = false;
    this.connEpoch++;
    if (!this.watcher.running && !this.watcher.starting) return;
    this.watcher.pause();
    window.clearTimeout(this.watchConfirmTimer);
    window.clearTimeout(this.watchGraceTimer);
    this.watchGraceTimer = window.setTimeout(() => {
      if (!this.connected) this.stopWatch(false, '连接断开太久，持续观察已停止');
    }, WATCH_DISCONNECT_GRACE_MS);
  }

  /** A server `error` reply (e.g. a glance that was not delivered): say so politely. */
  serverError(error: string): void {
    const text = /picture|image|frame|glance/i.test(error)
      ? '画面没有送到她那里（可能发得太频繁了），过几秒再试试吧'
      : `没有成功：${error}`;
    this.flash({ kind: 'error', text }, 5000);
    this.note(text);
  }

  /** Server's `watching` state (from any viewer). */
  setWatching(enabled: boolean): void {
    window.clearTimeout(this.watchConfirmTimer);
    if (!enabled) {
      const mine = this.watcher.running;
      this.watcher.stop(); // also cancels a start still waiting for permission or the picker
      if (mine) this.note('持续观察已关闭');
    }
    this.watchOn = enabled;
    this.renderWatch();
  }

  /** The page was hidden or closed: drop pending glances and stop observation. */
  private cancelCaptures(why: string): void {
    this.glanceGen++;
    cancelOneShotCaptures(); // a camera already open for "让她看看" is released now, not after its frame
    if (this.watcher.running || this.watcher.starting) this.stopWatch(true, why);
  }

  /** Is a capture started now still wanted after an await? */
  private wantedNow(): () => boolean {
    const gen = this.glanceGen;
    return () => gen === this.glanceGen && document.visibilityState === 'visible';
  }

  // ---- microphone -------------------------------------------------------------

  private bindMic(): void {
    const b = this.micButton;
    b.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 || this.voice.handsFreeOn) return;
      e.preventDefault();
      b.setPointerCapture(e.pointerId);
      this.voice.press();
    });
    const up = () => this.voice.release();
    b.addEventListener('pointerup', up);
    b.addEventListener('pointercancel', up);
    b.addEventListener('lostpointercapture', up);
    b.addEventListener('keydown', (e) => {
      if ((e.key === ' ' || e.key === 'Enter') && !e.repeat && !this.voice.handsFreeOn) {
        e.preventDefault();
        this.voice.press();
      }
    });
    b.addEventListener('keyup', (e) => {
      if (e.key === ' ' || e.key === 'Enter') up();
    });
    b.addEventListener('blur', up);
    b.addEventListener('contextmenu', (e) => e.preventDefault());
  }

  private renderVoice(state: VoiceState): void {
    const hf = this.voice.handsFreeOn;
    this.micButton.dataset.state = state;
    this.micButton.dataset.handsfree = String(hf);
    this.micButton.setAttribute('aria-label', hf ? '免提收音中' : state === 'listening' ? '正在听，松开发送' : '按住说话');
    this.micButton.title = hf ? '免提开着：直接说话就行' : '按住说话，松开发送';
    this.handsFreeBtn.setAttribute('aria-pressed', String(hf));
    if (state === 'listening' || state === 'starting') {
      if (!this.captionHeld) this.caption({ kind: 'listening', text: '' });
    } else if (state === 'idle' && !this.captionHeld) {
      this.caption(null);
    }
  }

  /** Hands-free with headphones: the owner starting to talk over her speech cuts it off, here and everywhere. */
  private bargeIn(mode: VoiceMode): void {
    if (mode !== 'handsfree' || !this.headphonesOn) return;
    // only the characters playing here: the server cuts the same ones for every viewer
    for (const agent of this.player.speakingAgents) {
      this.player.stop(agent);
      this.opts.send({ type: 'barge_in', agent });
    }
  }

  private sendVoice(text: string, info: { offsetMs: number; startedAt: number; lang: string; mode: VoiceMode }): void {
    if (info.mode === 'handsfree' && !this.headphonesOn && this.player.playedSince(info.startedAt - ECHO_MARGIN_MS)) {
      // probably her own voice from the speakers
      this.flash({ kind: 'error', text: '她说话时听到的声音没有发送' }, 2500);
      return;
    }
    const msg = { type: 'voice', text, final: true, lang: info.lang, offset_ms: info.offsetMs, mode: info.mode } as const;
    const unsent = () => this.flash({ kind: 'error', text: '连接断开了，这句话没有发出去' }, 3500);
    const ok = this.say(() => this.opts.send(msg), unsent);
    this.flash(ok ? { kind: 'sent', text } : { kind: 'error', text: '还没连上房间，这句话没有发出去' }, 2500);
  }

  /**
   * Send what the owner typed. While continuous observation is on, a fresh
   * frame goes out first, so the minds see what the owner is talking about.
   * Returns false when it was not sent (not connected); a queued line that
   * fails later is reported through `onUnsent`.
   */
  sendText(text: string): boolean {
    return this.say(
      () => this.opts.send({ type: 'user_say', text }),
      () => this.opts.onUnsent?.(text),
    );
  }

  /**
   * Send something the owner said, in order and on the connection it was said
   * on. Without observation and with nothing queued it goes out at once (and
   * the result is real); otherwise it waits for the fresh frame, and `unsent`
   * runs if it can no longer be delivered.
   */
  private say(send: () => boolean, unsent: () => void): boolean {
    if (!this.connected) return false;
    if (!this.watcher.running && this.chainLen === 0) return send();
    const epoch = this.connEpoch;
    this.chainLen++;
    this.sendChain = this.sendChain
      .then(async () => {
        if (epoch === this.connEpoch && this.watcher.running) {
          await Promise.race([this.watcher.sendFresh(), new Promise<boolean>((r) => window.setTimeout(() => r(false), 1500))]);
        }
        // never into a newer connection, and only if it really went out
        if (epoch !== this.connEpoch || !send()) unsent();
      })
      .catch((err) => {
        console.warn('[say] could not send', err);
        unsent();
      })
      .finally(() => {
        this.chainLen--;
      });
    return true;
  }

  private caption(c: Caption | null): void {
    if (this.captionHeld && c?.kind !== 'interim') return;
    if (c?.kind === 'interim') {
      this.captionHeld = false;
      window.clearTimeout(this.captionTimer);
    }
    this.opts.onCaption(c);
  }

  /** Show a caption for a while, then fall back to the live state. */
  private flash(c: Caption, ms: number): void {
    window.clearTimeout(this.captionTimer);
    this.captionHeld = true;
    this.opts.onCaption(c);
    this.captionTimer = window.setTimeout(() => {
      this.captionHeld = false;
      this.opts.onCaption(this.voice.active ? { kind: 'listening', text: '' } : null);
    }, ms);
  }

  // ---- speech audio -----------------------------------------------------------

  private async toggleAudio(): Promise<void> {
    if (this.player.enabled) {
      this.player.disable();
      this.opts.send({ type: 'audio_on', enabled: false });
      if (this.opts.rememberAudioKey) store(this.opts.rememberAudioKey, 'off');
    } else {
      if (!(await this.player.enable())) {
        this.flash({ kind: 'error', text: '浏览器没有允许播放声音' }, 3000);
        return;
      }
      this.opts.send({ type: 'audio_on', enabled: true });
      if (this.opts.rememberAudioKey) store(this.opts.rememberAudioKey, 'on');
    }
    this.renderAudio();
  }

  private renderAudio(): void {
    const on = this.player.enabled;
    this.audioBtn.setAttribute('aria-pressed', String(on));
    this.audioBtn.querySelector('svg')!.outerHTML = on ? ICONS.speaker : ICONS.speakerOff;
    this.audioBtn.title = on ? '声音开着：点一下静音' : '播放她们的声音';
  }

  // ---- vision -------------------------------------------------------------------

  private toggleMenu(anchor: HTMLButtonElement, title: string, pick: (s: VisionSource) => void): void {
    const open = !this.menu.hidden && this.menu.dataset.for === anchor.dataset.tool;
    this.closeMenu();
    if (open) return;
    this.menuTitle.textContent = title;
    this.menu.dataset.for = anchor.dataset.tool;
    this.menu.hidden = false;
    this.menuPick = pick;
    anchor.setAttribute('aria-expanded', 'true');
    this.menu.querySelector<HTMLButtonElement>('[data-source]:not([hidden])')?.focus();
  }

  private closeMenu(): void {
    this.menu.hidden = true;
    this.menuPick = null;
    this.glanceBtn.setAttribute('aria-expanded', 'false');
    this.watchBtn.setAttribute('aria-expanded', 'false');
  }

  private async glance(source: VisionSource): Promise<void> {
    if (this.glancing) return;
    this.glancing = true;
    this.glanceBtn.dataset.busy = 'true';
    const wanted = this.wantedNow();
    try {
      if (!wanted()) return;
      const frame = (this.watcher.source === source ? await this.watcher.grab() : null) ?? (await captureOnce(source, wanted));
      if (!wanted()) return; // hidden while capturing: don't send
      if (!this.opts.send({ type: 'glance', source, image: frame.image })) {
        this.flash({ kind: 'error', text: '还没连上房间，画面没有发出去' }, 3000);
        return;
      }
      this.opts.onTranscript?.({
        kind: 'user',
        who: 'user',
        name: this.opts.viewerName(),
        text: `给她看了一眼${SOURCE_LABEL[source]}`,
        image: frame.thumb,
      });
      await new Promise((r) => window.setTimeout(r, GLANCE_COOLDOWN_MS)); // the server's rate limit
    } catch (err) {
      if (err instanceof CaptureCancelled) return;
      console.warn('[glance] failed', err);
      const msg = describeVisionError(err, source);
      if (msg) this.flash({ kind: 'error', text: msg }, 4000);
    } finally {
      this.glancing = false;
      delete this.glanceBtn.dataset.busy;
    }
  }

  private async startWatch(source: VisionSource): Promise<void> {
    if (!this.connected) {
      this.flash({ kind: 'error', text: '还没连上房间，没法开始持续观察' }, 3000);
      return;
    }
    // still wanted once permission/picker returns: page visible, connected, not stopped meanwhile
    const visible = this.wantedNow();
    try {
      if (!(await this.watcher.start(source, () => visible() && this.connected))) return;
    } catch (err) {
      console.warn('[watch] could not open', source, err);
      const msg = describeVisionError(err, source);
      if (msg) this.flash({ kind: 'error', text: msg }, 4000);
      return;
    }
    if (!this.opts.send({ type: 'watch', enabled: true })) {
      this.watcher.stop();
      this.flash({ kind: 'error', text: '还没连上房间，没法开始持续观察' }, 3000);
      return;
    }
    this.watchOn = true;
    this.renderWatch();
    this.note(`开始持续观察${SOURCE_LABEL[source]}，每 30 秒一帧`);
    this.armWatchConfirm();
  }

  /** The server confirms with `watching: true`; without it (no observation module) stop again. */
  private armWatchConfirm(): void {
    window.clearTimeout(this.watchConfirmTimer);
    this.watchConfirmTimer = window.setTimeout(() => {
      if (!this.watcher.running) return;
      this.stopWatch(true, '服务器没有开启持续观察，已经停下了');
      this.flash({ kind: 'error', text: '服务器没有开启持续观察' }, 4000);
    }, WATCH_CONFIRM_MS);
  }

  private stopWatch(notify: boolean, why = '持续观察已关闭'): void {
    window.clearTimeout(this.watchConfirmTimer);
    window.clearTimeout(this.watchGraceTimer);
    const mine = this.watcher.running;
    this.watcher.stop();
    if (notify) this.opts.send({ type: 'watch', enabled: false });
    this.watchOn = false;
    this.renderWatch();
    if (mine) this.note(why);
  }

  private renderWatch(): void {
    const mine = this.watcher.running;
    const source = this.watcher.source;
    this.watchBtn.setAttribute('aria-pressed', String(this.watchOn));
    this.watchBtn.dataset.mine = String(mine);
    this.watchBtn.title = this.watchOn
      ? mine
        ? `正在持续观察${SOURCE_LABEL[source!]}：点一下停止`
        : '另一个窗口正在持续观察：点一下停止'
      : '持续观察：每 30 秒给她看一眼';
    this.opts.onWatching?.({ on: this.watchOn, mine, source });
  }

  private note(text: string): void {
    this.opts.onTranscript?.({ kind: 'note', who: 'system', name: '', text });
  }
}

function describeVisionError(err: unknown, source: VisionSource): string | null {
  const name = (err as { name?: string })?.name;
  if (source === 'screen' && name === 'NotAllowedError') return null; // the owner cancelled the picker
  if (name === 'NotAllowedError' || name === 'SecurityError') return `没有拿到${SOURCE_LABEL[source]}权限`;
  if (name === 'NotFoundError' || name === 'OverconstrainedError') return `没有找到${SOURCE_LABEL[source]}`;
  if (name === 'NotReadableError') return `${SOURCE_LABEL[source]}被别的程序占用了`;
  return `没能拿到${SOURCE_LABEL[source]}的画面`;
}

function load(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function store(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* not remembered */
  }
}
