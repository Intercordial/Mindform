import type { XRContext, XRModule } from './types';

/** Spatial audio while immersed (owner: XR UX): voices, instruments and ambient sounds come from where they are. */
export class XRAudio implements XRModule {
  constructor(private readonly ctx: XRContext) {}

  /** (stub: replaced by the implementation) */
  update(): void {
    void this.ctx;
  }
}
