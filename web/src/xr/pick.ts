import type { PickHit, Ray, XRContext, XRModule } from './types';

/**
 * Ray picking (owner: XR core): UI surfaces first, then characters (head
 * sphere + body capsule), objects (analytic shapes from the stage), then the
 * walkable floor (height-field march + nav grid).
 */
export class Picker implements XRModule {
  constructor(private readonly ctx: XRContext) {}

  pick(_ray: Ray): PickHit {
    return { kind: 'none', id: null, point: null, distance: Infinity };
  }

  /** (stub: replaced by the implementation) */
  update(): void {
    void this.ctx;
  }
}
