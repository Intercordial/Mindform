import type { XRContext, XRModule } from './types';

/** `?hands=1` (experimental, owner: XR UX): simple hand models and wave detection. */
export class XRHands implements XRModule {
  constructor(private readonly ctx: XRContext) {}

  /** (stub: replaced by the implementation) */
  update(): void {
    void this.ctx;
  }
}
