import type { XRContext, XRModule } from './types';

/** The sky while immersed (owner: XR core): the CSS sky of the 2D page does not exist in XR. */
export class XRSky implements XRModule {
  constructor(private readonly ctx: XRContext) {}

  /** (stub: replaced by the implementation) */
  update(): void {
    void this.ctx;
  }
}
