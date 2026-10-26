import type * as THREE from 'three';
import type { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import type { MediaControls } from '../media/media-controls';
import type { ClientMsg } from '../protocol';
import type { WorldView } from '../world/world-view';
import { XRAudio } from './audio';
import { XRHands } from './hands';
import { XRInput } from './input';
import { Interact } from './interact';
import { XRLabels } from './labels';
import { XRPanel } from './panel';
import { Picker } from './pick';
import { Presence } from './presence';
import { Rig } from './rig';
import { XRSessionControl } from './session';
import { XRSky } from './sky';
import { Telemetry } from './telemetry';
import { XRFeed, type XRContext, type XRModule } from './types';

export { XRFeed } from './types';

export interface XRModeDeps {
  renderer: THREE.WebGLRenderer;
  scene: THREE.Scene;
  camera: THREE.PerspectiveCamera;
  controls: OrbitControls;
  view: WorldView;
  media: MediaControls;
  send(msg: ClientMsg): boolean;
  feed: XRFeed;
  params: URLSearchParams;
  viewerName: string;
  /** The immersive session started (the page stops driving the camera). */
  onStart(): void;
  /** The immersive session ended (the page restores its camera view and size). */
  onEnd(): void;
}

/**
 * The immersive mode of the world view (docs/design/XR.md). It owns the XR
 * session, the owner's rig, input, in-world UI, spatial audio, presence and
 * telemetry; the page calls `update` from its animation loop while presenting.
 */
export class XRMode {
  readonly ctx: XRContext;
  readonly session: XRSessionControl;
  readonly rig: Rig;
  readonly input: XRInput;
  readonly picker: Picker;
  readonly presence: Presence;
  readonly telemetry: Telemetry;
  private readonly modules: XRModule[];

  constructor(private readonly deps: XRModeDeps) {
    this.rig = new Rig(deps.renderer, deps.scene, deps.camera, () => deps.view.stage);
    const ctx: XRContext = {
      renderer: deps.renderer,
      scene: deps.scene,
      camera: deps.camera,
      rig: this.rig,
      view: deps.view,
      media: deps.media,
      send: deps.send,
      feed: deps.feed,
      surfaces: new Set(),
      // replaced right below (the presence layer needs the context itself)
      presence: { pointAt: () => undefined, beginTalk: () => undefined, endTalk: () => undefined, gesture: () => undefined, facing: null },
      params: deps.params,
      debug: deps.params.get('debug') === '1',
      viewerName: deps.viewerName,
      exit: () => void this.session.end(),
    };
    this.ctx = ctx;
    this.presence = new Presence(ctx);
    ctx.presence = this.presence;
    // telemetry first: it captures errors from everything after it (and the 2D page, with ?debug=1)
    this.telemetry = new Telemetry(ctx);
    this.picker = new Picker(ctx);
    this.input = new XRInput(ctx, this.picker);
    this.session = new XRSessionControl(ctx, {
      onStart: (s) => this.start(s),
      onEnd: () => this.end(),
      prepare: () => this.prepare(),
    });
    // update order: input -> interaction -> rig -> presence -> audio -> labels/panel -> sky -> hands -> telemetry
    this.modules = [
      this.input,
      new Interact(ctx, this.input, this.picker),
      this.rig,
      this.presence,
      new XRAudio(ctx),
      new XRLabels(ctx),
      new XRPanel(ctx, this.telemetry),
      new XRSky(ctx),
      new XRHands(ctx),
      this.telemetry,
    ];
  }

  get presenting(): boolean {
    return this.deps.renderer.xr.isPresenting;
  }

  /** The "enter VR" button (null when the browser has no immersive-vr). */
  get button(): HTMLButtonElement {
    return this.session.button;
  }

  /** Called by the page inside its animation loop while presenting. */
  update(dt: number, now: number, frame: XRFrame | undefined): void {
    for (const m of this.modules) m.update?.(dt, now, frame);
  }

  /** The stage was rebuilt (layout changed). */
  stageChanged(): void {
    for (const m of this.modules) m.stageChanged?.();
  }

  /** Inside the enter-VR click (a user gesture): enable audio and warm the microphone before the session. */
  private async prepare(): Promise<void> {
    await this.deps.media.prepareImmersive();
  }

  private start(session: XRSession): void {
    this.deps.controls.enabled = false;
    this.deps.onStart();
    for (const m of this.modules) m.start?.(session);
  }

  private end(): void {
    for (const m of this.modules) m.end?.();
    this.deps.controls.enabled = true;
    this.deps.onEnd();
  }
}
