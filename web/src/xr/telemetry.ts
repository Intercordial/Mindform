import type { XRContext, XRModule } from './types';

/** `?debug=1` telemetry (owner: XR UX): errors, session info, frame statistics, `reload`. */
export class Telemetry implements XRModule {
  constructor(private readonly ctx: XRContext) {}

  /** (stub: replaced by the implementation) */
  update(): void {
    void this.ctx;
  }
}
