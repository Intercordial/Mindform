import type { Telemetry } from './telemetry';
import type { XRContext, XRModule } from './types';

/** The owner's in-world notebook (owner: XR UX): recent talk, caption, connection, toggles, debug page. */
export class XRPanel implements XRModule {
  constructor(
    private readonly ctx: XRContext,
    private readonly telemetry: Telemetry,
  ) {}

  /** (stub: replaced by the implementation) */
  update(): void {
    void this.ctx;
    void this.telemetry;
  }
}
