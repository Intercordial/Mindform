import type * as THREE from 'three';
import type { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import type { MediaControls } from '../media/media-controls';
import type { ClientMsg } from '../protocol';
import { QUALITY, XRFrameBudget, stepDownXR, xrQuality, type XRQuality } from '../world/quality';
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
  /** The area the page shows now: the session starts there. */
  startArea(): string;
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
  readonly sky: XRSky;
  readonly stageControl: XRStageControl;
  private readonly modules: XRModule[];
  private readonly failed = new Set<XRModule>();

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
    this.sky = new XRSky(ctx);
    this.stageControl = new XRStageControl(ctx);
    // update order: input -> interaction -> rig -> stage -> presence -> audio -> labels/panel -> sky -> hands -> telemetry
    this.modules = [
      this.input,
      new Interact(ctx, this.input, this.picker),
      this.rig,
      this.stageControl,
      this.presence,
      new XRAudio(ctx),
      new XRLabels(ctx),
      new XRPanel(ctx, this.telemetry),
      this.sky,
      new XRHands(ctx),
      this.telemetry,
    ];
  }

  get presenting(): boolean {
    return this.deps.renderer.xr.isPresenting;
  }

  /** The "enter VR" button (hidden when the browser has no immersive-vr). */
  get button(): HTMLButtonElement {
    return this.session.button;
  }

  /**
   * Called by the page inside its animation loop while presenting: first this
   * frame's head pose (so every module sees it), then the modules in order. A
   * module that throws is logged once and does not stop the frame.
   */
  update(dt: number, now: number, frame: XRFrame | undefined): void {
    this.rig.beginFrame(frame);
    const mods = this.modules;
    for (let i = 0; i < mods.length; i++) {
      const m = mods[i];
      if (!m.update) continue;
      try {
        m.update(dt, now, frame);
      } catch (err) {
        if (!this.failed.has(m)) console.error('[xr] module update failed:', err);
        this.failed.add(m);
      }
    }
  }

  /** What the browser end-to-end test reads (`window.__mindformXR` with `?debug=1`). */
  testHooks(frames: () => number): object {
    const rig = this.rig;
    const camera = this.deps.camera;
    const input = this.input;
    const round = (n: number) => Number(n.toFixed(3));
    return {
      get frames() {
        return frames();
      },
      pose: () => {
        const p = rig.headPosition(camera.position.clone());
        return {
          position: [round(p.x), round(p.y), round(p.z)],
          yaw: round(rig.headYaw()),
          area: rig.area(),
          // eye height above the rig's floor, and the rig itself
          eye: round(camera.position.y),
          rig: [round(rig.group.position.x), round(rig.group.position.y), round(rig.group.position.z), round(rig.group.rotation.y)],
        };
      },
      get lastPointer() {
        return input.lastPointer;
      },
      get lastHit() {
        return input.lastHit;
      },
      sky: () => this.sky.version,
      quality: () => this.stageControl.quality,
    };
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
    this.failed.clear();
    for (const m of this.modules) this.safely(() => m.start?.(session));
    this.rig.requestSpawn(this.deps.startArea());
  }

  private end(): void {
    for (const m of this.modules) this.safely(() => m.end?.());
    this.deps.controls.enabled = true;
    this.deps.onEnd();
  }

  private safely(fn: () => void): void {
    try {
      fn();
    } catch (err) {
      console.error('[xr] module failed:', err);
    }
  }
}

/**
 * The stage while immersed: the XR runtime quality (with its frame budget,
 * including the characters' outlines and shadows), the roof on as a ceiling,
 * the light blend and the characters' "away" tags from where the owner
 * stands, point sprites sized for the eye's viewport. The page restores its
 * own view blend, area and pixel scale when the session ends (`main.ts`
 * `onEnd`); the characters are drawn in full again.
 */
class XRStageControl implements XRModule {
  /** The runtime quality while immersed (null outside a session). */
  quality: XRQuality | null = null;
  private readonly budget: XRFrameBudget;
  private blend = -1;
  private applied = -1;
  private area = '';
  private pixelScaled = false;
  /** Seconds until the characters are checked again (models still loading). */
  private charactersIn = 0;

  constructor(private readonly ctx: XRContext) {
    this.budget = new XRFrameBudget((median, reference) => {
      const q = this.quality;
      const step = q ? stepDownXR(q) : null;
      if (!q || !step) return false;
      console.info(`[quality] XR frames are slow (median ${median.toFixed(1)} ms, display ${reference.toFixed(1)} ms): ${step}`);
      this.ctx.view.stage.setQuality(q);
      this.drawCharacters(q.outlines, q.characterShadows);
      return true;
    });
  }

  start(session: XRSession): void {
    this.quality = xrQuality(QUALITY);
    this.apply();
    this.blend = -1;
    this.area = '';
    this.budget.start(performance.now(), session.frameRate);
  }

  end(): void {
    this.budget.stop();
    this.quality = null;
    const stage = this.ctx.view.stage;
    stage.setRoofOverride(null);
    stage.setQuality(QUALITY);
    this.drawCharacters(true, true);
  }

  stageChanged(): void {
    if (!this.quality) return;
    // the page's onLayout reset the blend and the view area for its 2D camera: take them back
    this.apply();
    this.applied = -1;
    this.area = '';
  }

  update(dt: number, now: number): void {
    if (!this.quality) return;
    this.budget.frame(now);
    this.charactersIn -= dt;
    if (this.charactersIn <= 0) {
      // a model that loaded since is drawn like the others (nothing to do when they all are)
      this.charactersIn = 1;
      this.drawCharacters(this.quality.outlines, this.quality.characterShadows);
    }
    const stage = this.ctx.view.stage;
    if (!this.pixelScaled) {
      // fireflies: point size scales with half the eye's viewport height (known from the first posed frame)
      const eye = this.ctx.renderer.xr.getCamera().cameras[0] as (THREE.PerspectiveCamera & { viewport?: THREE.Vector4 }) | undefined;
      if (eye?.viewport && eye.viewport.w > 0) {
        stage.setPixelScale(eye.viewport.w / 2);
        this.pixelScaled = true;
      }
    }
    const area = this.ctx.rig.area();
    const target = area === 'garden' ? 1 : 0;
    this.blend = this.blend < 0 ? target : this.blend + (target - this.blend) * (1 - Math.exp(-2.5 * dt));
    if (Math.abs(this.blend - target) < 0.005) this.blend = target;
    if (Math.abs(this.blend - this.applied) > 0.01 || (this.blend === target && this.applied !== target)) {
      this.applied = this.blend;
      stage.setViewBlend(this.blend);
    }
    if (area !== this.area) {
      this.area = area;
      this.ctx.view.setViewArea(area);
    }
  }

  private apply(): void {
    const stage = this.ctx.view.stage;
    if (this.quality) stage.setQuality(this.quality);
    stage.setRoofOverride(1);
    this.pixelScaled = false;
    this.charactersIn = 0;
  }

  /** The characters' toon outlines and real shadows on or off. */
  private drawCharacters(outlines: boolean, shadows: boolean): void {
    const view = this.ctx.view;
    for (const id of view.agentIds) {
      const av = view.avatarOf(id);
      av?.setOutlines(outlines);
      av?.setCastShadow(shadows);
    }
  }
}
