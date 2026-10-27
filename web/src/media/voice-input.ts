import type { VoiceConfig } from '../protocol';

type Sdk = typeof import('microsoft-cognitiveservices-speech-sdk');
type Recognizer = import('microsoft-cognitiveservices-speech-sdk').SpeechRecognizer;

export type VoiceMode = 'ptt' | 'handsfree';
export type VoiceState = 'idle' | 'starting' | 'listening' | 'stopping';

export interface VoiceInputOptions {
  /** URL of `GET /voice/config`. */
  configUrl: string;
  onState(state: VoiceState, mode: VoiceMode | null): void;
  /** Live (interim) text of the phrase being spoken; '' when a phrase ends. */
  onInterim(text: string): void;
  /**
   * One final segment. `startedAt` and `endedAt` are when its first and last
   * interim arrived (performance.now()): about when the owner began and
   * stopped saying it (the final comes a little after).
   */
  onFinal(text: string, info: { offsetMs: number; startedAt: number; endedAt: number; lang: string; mode: VoiceMode }): void;
  /** The owner started a phrase (the first interim result after silence), e.g. to interrupt her speech. */
  onSpeechStart?(mode: VoiceMode): void;
  /** Something went wrong; a short message for the owner. */
  onError(message: string): void;
  /** After each config fetch: whether voice input is available now. */
  onConfig?(enabled: boolean): void;
}

interface Session {
  mode: VoiceMode;
  /** The owner released the button / turned hands-free off. */
  stopRequested: boolean;
  recognizer: Recognizer | null;
  stream: MediaStream | null;
  pending: string;
  phraseStart: number;
  phraseEnd: number;
  finished: boolean;
}

/** Keep listening this long after push-to-talk is released (the end of the last word). */
const PTT_TAIL_MS = 450;
const MIC_CONSTRAINTS: MediaStreamConstraints = {
  audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
  video: false,
};
/** Refresh the token this long before it expires. */
const REFRESH_EARLY_S = 60;

/**
 * Microphone -> Azure Speech continuous recognition in the browser, with a
 * short-lived token from the world server (`/voice/config`), refreshed before
 * it expires. Only final segments leave this class; interim text is for the
 * live caption. The SDK is loaded on demand, so pages without voice don't pay for it.
 */
export class VoiceInput {
  private config: VoiceConfig = { enabled: false };
  private sdk: Promise<Sdk> | null = null;
  private session: Session | null = null;
  private refreshTimer: number | undefined;
  /** The refresh in flight, so concurrent callers share it instead of racing. */
  private refreshing: Promise<void> | null = null;
  /** Only the latest refresh may install a token and schedule the next one. */
  private refreshGen = 0;
  private restartTimer: number | undefined;
  private failures = 0;
  private handsFree = false;
  /** A microphone stream kept open while immersed (`warmUp`): sessions record from clones of it. */
  private warm: MediaStream | null = null;
  private warming: Promise<boolean> | null = null;
  /** Push-to-talk pressed again while the last one is still winding down: it starts as soon as that one ends. */
  private pressPending = false;

  constructor(private readonly opts: VoiceInputOptions) {}

  get enabled(): boolean {
    return this.config.enabled && !!this.config.token && !!this.config.region && hasMic();
  }

  get lang(): string {
    return this.config.lang || 'zh-CN';
  }

  get active(): boolean {
    return this.session !== null;
  }

  get mode(): VoiceMode | null {
    return this.session?.mode ?? null;
  }

  /** Fetch the voice config (and token). Resolves to whether voice input is available. */
  async init(): Promise<boolean> {
    await this.refresh();
    if (this.enabled) void this.loadSdk().catch(() => undefined); // prefetch; errors surface on use
    return this.enabled;
  }

  /** The SDK chunk; a failed import is forgotten so the next attempt retries. */
  private loadSdk(): Promise<Sdk> {
    this.sdk ??= import('microsoft-cognitiveservices-speech-sdk').catch((err: unknown) => {
      this.sdk = null;
      throw err;
    });
    return this.sdk;
  }

  /** Re-fetch the config and token; concurrent calls share one request. */
  private refresh(): Promise<void> {
    this.refreshing ??= this.fetchConfig().finally(() => {
      this.refreshing = null;
    });
    return this.refreshing;
  }

  private async fetchConfig(): Promise<void> {
    const gen = ++this.refreshGen;
    window.clearTimeout(this.refreshTimer);
    let next = 30; // retry soon after a network error, keeping the old token meanwhile
    let disabled = false;
    try {
      const r = await fetch(this.opts.configUrl, { cache: 'no-store' });
      if (r.status === 404) {
        disabled = true; // a world server without voice support
      } else {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const cfg = (await r.json()) as VoiceConfig;
        if (gen !== this.refreshGen) return;
        const valid = !!cfg && typeof cfg === 'object' && cfg.enabled === true && !!cfg.token && !!cfg.region;
        if (valid) {
          this.config = cfg;
          next = Math.max(15, (cfg.expires_in ?? 600) - REFRESH_EARLY_S);
          // a running recognizer uses the new token when it reconnects
          const rec = this.session?.recognizer;
          if (rec) rec.authorizationToken = cfg.token!;
        } else {
          disabled = true;
        }
      }
    } catch (err) {
      console.warn('[voice] could not fetch /voice/config', err);
    }
    if (gen !== this.refreshGen) return;
    if (disabled) {
      next = 0;
      this.config = { enabled: false };
      this.shutDown();
    }
    this.opts.onConfig?.(this.enabled);
    window.clearTimeout(this.refreshTimer);
    if (next > 0) this.refreshTimer = window.setTimeout(() => void this.refresh(), next * 1000);
  }

  /**
   * Open the microphone now and keep it open (call from a user gesture, e.g.
   * before entering VR, where no permission prompt can be answered): later
   * sessions record from a clone of this stream, so pressing push-to-talk
   * neither reopens the device nor prompts again. Resolves to whether it is open.
   */
  warmUp(): Promise<boolean> {
    if (this.warm?.active) return Promise.resolve(true);
    if (!this.enabled) return Promise.resolve(false);
    this.warming ??= navigator.mediaDevices
      .getUserMedia(MIC_CONSTRAINTS)
      .then((stream) => {
        this.warm = stream;
        return true;
      })
      .catch((err: unknown) => {
        console.warn('[voice] could not open the microphone ahead of time', err);
        this.opts.onError(describeStartError(err));
        return false;
      })
      .finally(() => {
        this.warming = null;
      });
    return this.warming;
  }

  /** Close the stream opened by `warmUp` (sessions in progress keep their own clone). */
  releaseWarm(): void {
    if (this.warm) stopTracks(this.warm);
    this.warm = null;
  }

  /** Whether a stream opened by `warmUp` is still live. */
  get warmed(): boolean {
    return !!this.warm?.active;
  }

  /** Voice was switched off on the server: stop listening now and leave hands-free. */
  private shutDown(): void {
    this.releaseWarm();
    this.handsFree = false;
    this.pressPending = false;
    window.clearTimeout(this.restartTimer);
    const s = this.session;
    if (s) {
      s.stopRequested = true;
      this.finish(s, false);
    }
  }

  /** Push-to-talk pressed (during the last one's tail or stop it waits for that to end, see `finish`). */
  press(): void {
    if (this.handsFree) return;
    const s = this.session;
    if (s) {
      if (s.mode === 'ptt' && s.stopRequested) this.pressPending = true;
      return;
    }
    void this.start('ptt');
  }

  /** Push-to-talk released: keep a short tail, then stop (pending text is finalized). */
  release(): void {
    this.pressPending = false; // released before it could start
    const s = this.session;
    if (!s || s.mode !== 'ptt' || s.stopRequested) return;
    s.stopRequested = true;
    if (s.recognizer) window.setTimeout(() => void this.stopSession(s), PTT_TAIL_MS);
    // still starting: start() sees stopRequested and winds down
  }

  setHandsFree(on: boolean): void {
    this.handsFree = on;
    window.clearTimeout(this.restartTimer);
    this.failures = 0;
    const s = this.session;
    if (on) {
      if (s?.mode === 'ptt') return; // PTT in progress; start after it ends
      if (!s) void this.start('handsfree');
    } else if (s?.mode === 'handsfree') {
      s.stopRequested = true;
      if (s.recognizer) void this.stopSession(s);
    }
  }

  get handsFreeOn(): boolean {
    return this.handsFree;
  }

  private async start(mode: VoiceMode): Promise<void> {
    if (!this.enabled) {
      this.opts.onError('语音识别没有配置好');
      return;
    }
    const s: Session = {
      mode,
      stopRequested: false,
      recognizer: null,
      stream: null,
      pending: '',
      phraseStart: 0,
      phraseEnd: 0,
      finished: false,
    };
    this.session = s;
    this.opts.onState('starting', mode);
    /** Released, switched off, torn down or disabled while we were waiting. */
    const cancelled = () => s.finished || s.stopRequested || this.session !== s || !this.enabled;
    try {
      // one step at a time, so the microphone is never left open by a failure elsewhere
      const sdk = await this.loadSdk();
      if (cancelled()) return this.endEarly(s);
      // a warm stream (immersed) is cloned: no new capture, no prompt, and stopping the clone leaves it open
      const stream = this.warm?.active ? this.warm.clone() : await navigator.mediaDevices.getUserMedia(MIC_CONSTRAINTS);
      if (s.finished || this.session !== s) {
        stopTracks(stream); // torn down while the permission prompt was open
        return;
      }
      s.stream = stream;
      if (cancelled()) return this.endEarly(s);
      const cfg = sdk.SpeechConfig.fromAuthorizationToken(this.config.token!, this.config.region!);
      cfg.speechRecognitionLanguage = this.lang;
      const rec = new sdk.SpeechRecognizer(cfg, sdk.AudioConfig.fromStreamInput(stream));
      s.recognizer = rec;
      const phrases = (this.config.phrases ?? []).filter((x) => typeof x === 'string' && x.trim());
      if (phrases.length) sdk.PhraseListGrammar.fromRecognizer(rec).addPhrases(phrases);
      rec.recognizing = (_r, e) => {
        s.phraseEnd = performance.now();
        if (!s.phraseStart) {
          s.phraseStart = s.phraseEnd;
          this.opts.onSpeechStart?.(s.mode);
        }
        s.pending = e.result.text;
        this.opts.onInterim(e.result.text);
      };
      rec.recognized = (_r, e) => {
        const text = e.result.text?.trim() ?? '';
        const startedAt = s.phraseStart || performance.now();
        const endedAt = s.phraseEnd || performance.now();
        s.pending = '';
        s.phraseStart = s.phraseEnd = 0;
        this.opts.onInterim('');
        if (e.result.reason === sdk.ResultReason.RecognizedSpeech && text) {
          this.failures = 0;
          this.opts.onFinal(text, { offsetMs: Math.round(e.result.offset / 10_000), startedAt, endedAt, lang: this.lang, mode: s.mode });
        }
      };
      rec.canceled = (_r, e) => {
        if (e.reason === sdk.CancellationReason.Error) {
          console.warn('[voice] recognition canceled', e.errorCode, e.errorDetails);
          if (e.errorCode === sdk.CancellationErrorCode.AuthenticationFailure) void this.refresh();
          this.opts.onError(describeCancel(e.errorCode, sdk));
          this.failures++;
        }
        this.finish(s);
      };
      rec.sessionStopped = () => this.finish(s);
      await new Promise<void>((resolve, reject) => rec.startContinuousRecognitionAsync(resolve, (e) => reject(new Error(e))));
      if (s.finished) return;
      if (s.stopRequested || this.session !== s || !this.enabled) {
        // released or switched off while connecting: PTT keeps its tail, hands-free stops now
        window.setTimeout(() => void this.stopSession(s), mode === 'ptt' && this.enabled ? PTT_TAIL_MS : 0);
        return;
      }
      this.opts.onState('listening', mode);
    } catch (err) {
      if (!s.finished) {
        console.warn('[voice] could not start', err);
        this.opts.onError(describeStartError(err));
        this.failures++;
      }
      this.finish(s); // stops the microphone if it was opened
    }
  }

  /** Wind down a session cancelled before recognition started. */
  private endEarly(s: Session): void {
    const tap = s.mode === 'ptt' && s.stopRequested && !s.finished && this.enabled;
    this.finish(s, false);
    if (tap) this.opts.onError('按住按钮说话，说完再松开');
  }

  private async stopSession(s: Session): Promise<void> {
    if (s.finished) return;
    this.opts.onState('stopping', s.mode);
    const rec = s.recognizer;
    if (rec) {
      try {
        await new Promise<void>((resolve, reject) => rec.stopContinuousRecognitionAsync(resolve, (e) => reject(new Error(e))));
      } catch (err) {
        console.warn('[voice] stop failed', err);
      }
    }
    this.finish(s);
  }

  /** Tear a session down exactly once; restart hands-free if it ended by itself. */
  private finish(s: Session, flush = true): void {
    if (s.finished) return;
    s.finished = true;
    // a phrase that never got its final result (stopped mid-word) is still worth sending
    const pending = flush ? s.pending.trim() : '';
    if (pending) {
      this.opts.onInterim('');
      const now = performance.now();
      this.opts.onFinal(pending, { offsetMs: 0, startedAt: s.phraseStart || now, endedAt: s.phraseEnd || now, lang: this.lang, mode: s.mode });
    }
    s.pending = '';
    const rec = s.recognizer;
    s.recognizer = null;
    if (rec) {
      rec.recognizing = rec.recognized = () => undefined;
      rec.canceled = () => undefined;
      rec.sessionStopped = () => undefined;
      try {
        rec.close();
      } catch {
        /* already closed */
      }
    }
    if (s.stream) stopTracks(s.stream);
    s.stream = null;
    if (this.session === s) this.session = null;
    this.opts.onState('idle', null);
    if (this.pressPending && !this.session) {
      // a push-to-talk pressed while this one wound down (its finals have gone out above)
      this.pressPending = false;
      if (!this.handsFree && this.enabled) {
        void this.start('ptt');
        return;
      }
    }
    if (this.handsFree && this.enabled && !(s.mode === 'handsfree' && s.stopRequested)) {
      if (this.failures >= 3) {
        this.handsFree = false;
        this.opts.onError('语音识别连续失败，免提已关闭');
        this.opts.onState('idle', null);
        return;
      }
      const delay = s.mode === 'ptt' ? 0 : 1500 * 2 ** this.failures;
      this.restartTimer = window.setTimeout(() => {
        if (this.handsFree && this.enabled && !this.session) void this.start('handsfree');
      }, delay);
    }
  }
}

function stopTracks(stream: MediaStream): void {
  stream.getTracks().forEach((t) => t.stop());
}

function hasMic(): boolean {
  return typeof navigator !== 'undefined' && !!navigator.mediaDevices?.getUserMedia;
}

function describeStartError(err: unknown): string {
  const name = (err as { name?: string })?.name;
  if (name === 'NotAllowedError' || name === 'SecurityError') return '没有拿到麦克风权限';
  if (name === 'NotFoundError' || name === 'OverconstrainedError') return '没有找到麦克风';
  if (name === 'NotReadableError') return '麦克风被别的程序占用了';
  return '语音识别没能启动';
}

function describeCancel(code: number, sdk: Sdk): string {
  switch (code) {
    case sdk.CancellationErrorCode.AuthenticationFailure:
    case sdk.CancellationErrorCode.Forbidden:
      return '语音识别的凭证失效了，正在刷新';
    case sdk.CancellationErrorCode.ConnectionFailure:
    case sdk.CancellationErrorCode.ServiceTimeout:
      return '连不上语音识别服务';
    case sdk.CancellationErrorCode.TooManyRequests:
      return '语音识别请求太频繁';
    default:
      return '语音识别出错了';
  }
}
