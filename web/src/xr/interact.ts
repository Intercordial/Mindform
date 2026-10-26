import type { XRInput } from './input';
import type { Picker } from './pick';
import type { XRContext, XRModule } from './types';

/**
 * What a select means (owner: XR core): tap/hold on UI, characters, objects
 * and floor (docs/design/XR.md §3) — teleport with a target marker, pointing
 * and push-to-talk through `ctx.presence`, highlights.
 */
export class Interact implements XRModule {
  constructor(
    private readonly ctx: XRContext,
    private readonly input: XRInput,
    private readonly picker: Picker,
  ) {}

  /** (stub: replaced by the implementation) */
  update(): void {
    void this.ctx;
    void this.input;
    void this.picker;
  }
}
