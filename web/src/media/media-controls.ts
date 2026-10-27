import type { AddressedBy, ClientMsg, VisionSource, VoiceMsg } from '../protocol';
import type { TranscriptEntry } from '../world/world-view';
import { overlapsHold } from '../xr/logic';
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

/** Who a line the owner says while immersed is for, and why (`voice.to` / `voice.by`). */
export interface Addressee {
  to: string;
  by: AddressedBy;
}

/** Picks the addressee of a hands-free line from when it was spoken (performance.now() clock). */
export type AddresseeProvider = (startedAt: number, endedAt: number) => { to: string; by: 'facing' } | null;

/** One pinch-and-hold on a character (`talkTo` .. `endTalk`, then until its finals have gone out). */
interface Talk {
  to: string;
  /** When the pinch began and was released (performance.now() clock); null while held. */
  since: number;
  releasedAt: number | null;
  timer: number | undefined;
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
 * Pinch-to-talk: a push-to-talk session's finals are the pinched character's
 * until it ends; hands-free, so is a phrase that overlapped the hold, if its
 * final arrives within this time after the release.
 */
const TALK_KEEP_MS = 6000;
/** A microphone warmed for VR is closed again if no immersive session starts within this time. */
const WARM_UNUSED_MS = 45_000;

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
  /** `?headphones=` as the URL says it (an explicit `1` keeps headphones on while immersed too). */
  private readonly headphonesParam: string | null;
  /** While immersed: the headphones setting in force (Vision Pro has open speakers); null outside a session. */
  private immersiveHeadphones: boolean | null = null;
  /** Immersive mode (XR): prepared in the enter-VR click, entered, and the warm-microphone release timer. */
  private prepared = false;
  private immersive = false;
  private warmTimer: number | undefined;
  /** Pinch-and-hold on a character: her id, until the finals of that push-to-talk have gone out. */
  private talk: Talk | null = null;
  /** A released pinch whose push-to-talk was still winding down when the next pinch began: its finals stay hers. */
  private prevTalk: Talk | null = null;
  private addressee: AddresseeProvider | null = null;
  private voiceState: VoiceState = 'idle';
  private readonly changeListeners = new Set<() => void>();

  constructor(private readonly opts: MediaControlsOptions) {
    const pet = opts.variant === 'pet';
    // `?headphones=0|1` sets and remembers the setting
    const hp = new URLSearchParams(location.search).get('headphones');
    this.headphonesParam = hp;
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
      this.handsFree = !this.voice.handsFreeOn;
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

  /**
   * The setting in force now: while immersed, Vision Pro plays through open
   * speakers, so it is off (echo guard on, no barge-in by voice) unless the URL
   * says `?headphones=1`; the 2D setting comes back when the session ends.
   */
  get headphonesNow(): boolean {
    return this.immersiveHeadphones ?? this.headphonesOn;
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
      : /in person \(XR\)/.test(error)
        ? '你正戴着头显在场，退出 VR 之后才能换地块'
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
    this.voiceState = state;
    // the push-to-talk session of a pinch ended: all its finals have been delivered (a hands-free session
    // starting after it hears phrases begun after the release: never the pinch's)
    if (state === 'idle' && !this.voice.active) {
      this.forget(this.prevTalk);
      if (this.talk && this.talk.releasedAt !== null) this.forget(this.talk);
    }
    this.emitChange();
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
    if (mode !== 'handsfree' || !this.headphonesNow) return;
    // only the characters playing here: the server cuts the same ones for every viewer
    for (const agent of this.player.speakingAgents) {
      this.player.stop(agent);
      this.opts.send({ type: 'barge_in', agent });
    }
  }

  private sendVoice(text: string, info: { offsetMs: number; startedAt: number; endedAt?: number; lang: string; mode: VoiceMode }): void {
    if (info.mode === 'handsfree' && !this.headphonesNow && this.player.playedSince(info.startedAt - ECHO_MARGIN_MS)) {
      // probably her own voice from the speakers
      this.flash({ kind: 'error', text: '她说话时听到的声音没有发送' }, 2500);
      return;
    }
    const msg: VoiceMsg = { type: 'voice', text, final: true, lang: info.lang, offset_ms: info.offsetMs, mode: info.mode };
    const to = this.addresseeOf(info.startedAt, info.endedAt ?? performance.now(), info.mode);
    if (to) {
      msg.to = to.to;
      msg.by = to.by;
    }
    const unsent = () => this.flash({ kind: 'error', text: '连接断开了，这句话没有发出去' }, 3500);
    const ok = this.say(() => this.opts.send(msg), unsent);
    this.flash(ok ? { kind: 'sent', text } : { kind: 'error', text: '还没连上房间，这句话没有发出去' }, 2500);
  }

  /**
   * The addressee of a final spoken from `startedAt` to `endedAt`: the pinched
   * character (all of her push-to-talk session; hands-free, a phrase that
   * overlapped the hold), else the faced one (hands-free).
   */
  private addresseeOf(startedAt: number, endedAt: number, mode: VoiceMode): Addressee | null {
    if (mode === 'ptt') {
      // while an earlier push-to-talk winds down, the next one has not started: every final is still the earlier pinch's
      const t = this.prevTalk ?? this.talk;
      if (t) return { to: t.to, by: 'pinch' };
    } else if (this.talk) {
      const t = this.talk;
      const held = overlapsHold(startedAt, endedAt, t.since, t.releasedAt);
      // after the release, the first final is the last the pinch can have (the next phrase begins after it)
      if (t.releasedAt !== null) this.forget(t);
      if (held) return { to: t.to, by: 'pinch' };
    }
    if (this.voice.handsFreeOn && this.addressee) return this.addressee(startedAt, endedAt);
    return null;
  }

  // ---- immersive mode (XR) ------------------------------------------------------

  /**
   * Called inside the "enter VR" click (a user gesture), before the immersive
   * session starts: turn audio on (and tell the server) and open the
   * microphone now, so no permission prompt appears while immersed (the page
   * is invisible then). Both start synchronously inside the gesture. Resolves
   * at once when there is nothing to do; with voice configured it waits for
   * the microphone (its permission prompt, the first time).
   */
  async prepareImmersive(): Promise<void> {
    const audio = this.player.enabled ? Promise.resolve(true) : this.setAudio(true);
    const mic = this.voice.enabled ? this.voice.warmUp() : Promise.resolve(false);
    await Promise.all([audio, mic]);
    this.prepared = true;
    // closed again if the session never starts (consent declined); see enterImmersive
    window.clearTimeout(this.warmTimer);
    if (!this.immersive) this.warmTimer = window.setTimeout(() => this.releaseImmersive(), WARM_UNUSED_MS);
  }

  /** Whether `prepareImmersive` already ran (or has nothing to do): the enter-VR click can request the session at once. */
  get immersiveReady(): boolean {
    return this.prepared || (this.player.enabled && (!this.voice.enabled || this.voice.warmed));
  }

  /**
   * The immersive session started: keep the warm microphone until
   * `releaseImmersive`, and listen as on open speakers (`headphonesNow`).
   */
  enterImmersive(): void {
    this.immersive = true;
    this.immersiveHeadphones = this.headphonesParam === '1';
    window.clearTimeout(this.warmTimer);
    this.emitChange();
  }

  /** The immersive session ended: close the warm microphone, end a pinch-to-talk still held, the 2D headphones setting again. */
  releaseImmersive(): void {
    this.immersive = false;
    this.prepared = false;
    this.immersiveHeadphones = null;
    window.clearTimeout(this.warmTimer);
    if (this.talk && this.talk.releasedAt === null) this.endTalk();
    this.voice.releaseWarm();
    this.emitChange();
  }

  /** Speech audio on or off (as the toolbar button does). Resolves to whether audio is now as asked. */
  async setAudio(on: boolean): Promise<boolean> {
    if (on === this.player.enabled) return true;
    if (!on) {
      this.player.disable();
      this.opts.send({ type: 'audio_on', enabled: false });
      if (this.opts.rememberAudioKey) store(this.opts.rememberAudioKey, 'off');
    } else {
      if (!(await this.player.enable())) {
        this.flash({ kind: 'error', text: '浏览器没有允许播放声音' }, 3000);
        return false;
      }
      this.opts.send({ type: 'audio_on', enabled: true });
      if (this.opts.rememberAudioKey) store(this.opts.rememberAudioKey, 'on');
    }
    this.renderAudio();
    return true;
  }

  get audioOn(): boolean {
    return this.player.enabled;
  }

  /** Voice input is configured on the server and the browser has a microphone. */
  get voiceEnabled(): boolean {
    return this.voice.enabled;
  }

  /** Microphone state (idle / starting / listening / stopping). */
  get micState(): VoiceState {
    return this.voiceState;
  }

  /** Hands-free listening (as the toolbar button does). */
  get handsFree(): boolean {
    return this.voice.handsFreeOn;
  }

  set handsFree(on: boolean) {
    if (on === this.voice.handsFreeOn) return;
    this.voice.setHandsFree(on);
    this.renderVoice(on ? 'starting' : 'idle');
  }

  /** The character a pinch-to-talk is addressed to, while it is held. */
  get talkingTo(): string | null {
    return this.talk && this.talk.releasedAt === null ? this.talk.to : null;
  }

  /**
   * Push-to-talk to one character (pinch-and-hold on her while immersed): the
   * finals of this push-to-talk carry `to` and `by: 'pinch'`. With hands-free
   * on, the phrases said while holding carry it (begun before the release and
   * still going when the pinch began).
   */
  talkTo(agentId: string): void {
    const t = this.talk;
    if (t && t.releasedAt !== null && this.voice.mode === 'ptt') {
      // its push-to-talk still winds down (this press starts after it ends): what it still delivers is for her
      this.forget(this.prevTalk);
      this.prevTalk = t;
    } else {
      this.forget(t);
    }
    this.talk = { to: agentId, since: performance.now(), releasedAt: null, timer: undefined };
    this.voice.press();
    this.emitChange();
  }

  /** Push-to-talk released; the addressee stays for the finals still on their way (until that session ends, else ~6 s). */
  endTalk(): void {
    this.voice.release();
    const t = this.talk;
    if (!t || t.releasedAt !== null) return;
    t.releasedAt = performance.now();
    // a push-to-talk session delivers its last finals when it ends, however long its stop takes (renderVoice)
    if (this.voice.mode !== 'ptt') t.timer = window.setTimeout(() => this.forget(t), TALK_KEEP_MS);
    this.emitChange();
  }

  /** A pinch is over: its finals have gone out (or it was replaced). */
  private forget(t: Talk | null): void {
    if (!t) return;
    window.clearTimeout(t.timer);
    if (this.talk === t) this.talk = null;
    else if (this.prevTalk === t) this.prevTalk = null;
    else return;
    this.emitChange();
  }

  /** Chooses the addressee of hands-free lines (the character the owner faces while immersed); null removes it. */
  setAddresseeProvider(fn: AddresseeProvider | null): void {
    this.addressee = fn;
  }

  /** Audio, hands-free, microphone or pinch-to-talk state changed (for the in-world panel). */
  onChange(fn: () => void): () => void {
    this.changeListeners.add(fn);
    return () => this.changeListeners.delete(fn);
  }

  private emitChange(): void {
    for (const fn of this.changeListeners) fn();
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
    await this.setAudio(!this.player.enabled);
  }

  private renderAudio(): void {
    this.emitChange();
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
