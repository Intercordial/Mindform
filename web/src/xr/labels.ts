import type { XRContext, XRModule } from './types';

/** Name tags, status and speech bubbles as 3D billboards (owner: XR UX); the DOM overlays are invisible in XR. */
export class XRLabels implements XRModule {
  constructor(private readonly ctx: XRContext) {}

  /** (stub: replaced by the implementation) */
  update(): void {
    void this.ctx;
  }
}
