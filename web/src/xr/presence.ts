import type { PresenceApi, XRContext, XRModule } from './types';

/**
 * The owner's presence (owner: XR UX): facing tracker (head cone, dwell,
 * hysteresis), `presence` / `point` / `gesture` messages, the addressee of
 * push-to-talk and hands-free speech (`voice.to`), characters glancing back.
 */
export class Presence implements PresenceApi, XRModule {
  facing: string | null = null;

  constructor(private readonly ctx: XRContext) {}

  pointAt(_id: string): void {}

  beginTalk(_agentId: string): void {}

  endTalk(): void {}

  gesture(_kind: 'wave'): void {}

  /** (stub: replaced by the implementation) */
  update(): void {
    void this.ctx;
  }
}
