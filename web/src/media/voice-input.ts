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
  /** One final segment. `startedAt` is when its first interim arrived (performance.now()). */
  onFinal(text: string, info: { offsetMs: number; startedAt: number; lang: string }): void;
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
  finished: boolean;
}

/** Keep listening this long after push-to-talk is released (the end of the last word). */
const PTT_TAIL_MS = 450;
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
  private restartTimer: number | undefined;
  private failures = 0;
  private handsFree = false;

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
    if (this.enabled) this.sdk ??= import('microsoft-cognitiveservices-speech-sdk');
    return this.enabled;
  }

  private async refresh(): Promise<void> {
    window.clearTimeout(this.refreshTimer);
    let next = 30;
    try {
      const r = await fetch(this.opts.configUrl, { cache: 'no-store' });
      if (r.status === 404) {
        // a world server without voice support
        this.config = { enabled: false };
        this.opts.onConfig?.(false);
        return;
      }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const cfg = (await r.json()) as VoiceConfig;
      this.config = cfg && typeof cfg === 'object' ? cfg : { enabled: false };
      if (this.config.enabled && this.config.token) {
        next = Math.max(15, (this.config.expires_in ?? 600) - REFRESH_EARLY_S);
        // a running recognizer uses the new token when it reconnects
        const rec = this.session?.recognizer;
        if (rec) rec.authorizationToken = this.config.token;
      } else {
        next = 0;
      }
    } catch (err) {
      // keep the old token (it may still be valid) and try again soon
      console.warn('[voice] could not fetch /voice/config', err);
    }
    this.opts.onConfig?.(this.enabled);
    if (next > 0) this.refreshTimer = window.setTimeout(() => void this.refresh(), next * 1000);
  }

  /** Push-to-talk pressed. */
  press(): void {
    if (this.handsFree || this.session) return;
    void this.start('ptt');
  }

  /** Push-to-talk released: keep a short tail, then stop (pending text is finalized). */
  release(): void {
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
      finished: false,
    };
    this.session = s;
    this.opts.onState('starting', mode);
    try {
      const [sdk, stream] = await Promise.all([
        (this.sdk ??= import('microsoft-cognitiveservices-speech-sdk')),
        navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
          video: false,
        }),
      ]);
      s.stream = stream;
      if (s.stopRequested && mode === 'ptt') {
        // a tap, not a hold
        this.finish(s);
        this.opts.onError('按住按钮说话，说完再松开');
        return;
      }
      const cfg = sdk.SpeechConfig.fromAuthorizationToken(this.config.token!, this.config.region!);
      cfg.speechRecognitionLanguage = this.lang;
      const rec = new sdk.SpeechRecognizer(cfg, sdk.AudioConfig.fromStreamInput(stream));
      s.recognizer = rec;
      const phrases = (this.config.phrases ?? []).filter((x) => typeof x === 'string' && x.trim());
      if (phrases.length) sdk.PhraseListGrammar.fromRecognizer(rec).addPhrases(phrases);
      rec.recognizing = (_r, e) => {
        if (!s.phraseStart) s.phraseStart = performance.now();
        s.pending = e.result.text;
        this.opts.onInterim(e.result.text);
      };
      rec.recognized = (_r, e) => {
        const text = e.result.text?.trim() ?? '';
        const startedAt = s.phraseStart || performance.now();
        s.pending = '';
        s.phraseStart = 0;
        this.opts.onInterim('');
        if (e.result.reason === sdk.ResultReason.RecognizedSpeech && text) {
          this.failures = 0;
          this.opts.onFinal(text, { offsetMs: Math.round(e.result.offset / 10_000), startedAt, lang: this.lang });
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
      this.opts.onState('listening', mode);
      if (s.stopRequested) window.setTimeout(() => void this.stopSession(s), mode === 'ptt' ? PTT_TAIL_MS : 0);
    } catch (err) {
      console.warn('[voice] could not start', err);
      this.opts.onError(describeStartError(err));
      this.failures++;
      this.finish(s);
    }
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
  private finish(s: Session): void {
    if (s.finished) return;
    s.finished = true;
    // a phrase that never got its final result (stopped mid-word) is still worth sending
    const pending = s.pending.trim();
    if (pending) {
      this.opts.onInterim('');
      this.opts.onFinal(pending, { offsetMs: 0, startedAt: s.phraseStart || performance.now(), lang: this.lang });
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
    s.stream?.getTracks().forEach((t) => t.stop());
    s.stream = null;
    if (this.session === s) this.session = null;
    this.opts.onState('idle', null);
    if (this.handsFree && !(s.mode === 'handsfree' && s.stopRequested)) {
      if (this.failures >= 3) {
        this.handsFree = false;
        this.opts.onError('语音识别连续失败，免提已关闭');
        this.opts.onState('idle', null);
        return;
      }
      const delay = s.mode === 'ptt' ? 0 : 1500 * 2 ** this.failures;
      this.restartTimer = window.setTimeout(() => {
        if (this.handsFree && !this.session) void this.start('handsfree');
      }, delay);
    }
  }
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
