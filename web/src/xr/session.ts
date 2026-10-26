import type { XRContext } from './types';

export interface SessionHooks {
  /** Inside the button's click (user gesture), before requestSession: audio on, microphone warm. */
  prepare(): Promise<void>;
  onStart(session: XRSession): void;
  onEnd(): void;
}

/**
 * Immersive-session control (owner: XR core): feature detection, the
 * "enter VR" button, requestSession with `local-floor` (+ `hand-tracking` with
 * `?hands=1`), the framebuffer scale, and the start/end lifecycle.
 */
export class XRSessionControl {
  readonly button: HTMLButtonElement;

  constructor(
    private readonly ctx: XRContext,
    private readonly hooks: SessionHooks,
  ) {
    this.button = document.createElement('button');
    this.button.hidden = true;
    void this.hooks;
  }

  /** End the session (no-op when not presenting). */
  async end(): Promise<void> {
    await this.ctx.renderer.xr.getSession()?.end();
  }
}
