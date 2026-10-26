import type { Picker } from './pick';
import type { XRContext, XRModule, XRPointerEvent } from './types';

/**
 * XR input (owner: XR core): input-source slots 0..3 created before the
 * session, select start/end/move as `XRPointerEvent`s with world rays and
 * hits, hover rays for tracked pointers (controllers).
 */
export class XRInput implements XRModule {
  private readonly listeners = new Set<(e: XRPointerEvent) => void>();

  constructor(
    private readonly ctx: XRContext,
    private readonly picker: Picker,
  ) {}

  onPointer(fn: (e: XRPointerEvent) => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  /** (stub: replaced by the implementation) */
  update(): void {
    void this.ctx;
    void this.picker;
  }
}
