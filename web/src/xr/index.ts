import * as THREE from 'three';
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

/** Client messages kept for the browser test (`?debug=1` only). */
const SENT_LOG = 400;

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
  /** The area of the focus plot the page shows now: the session starts there ('' or unknown: the plot's first). */
  startArea(): string;
  /** The immersive session started (the page stops driving the camera). */
  onStart(): void;
  /** The immersive session ended (the page restores its camera view and size). */
  onEnd(): void;
}

/**
 * The immersive mode of the world view (docs/design/XR.md). It owns the XR
 * session, the owner's rig, input, in-world UI, spatial audio, presence and
 * telemetry; the page calls `update` from its animation loop while presenting
 * and `layoutChanged` whenever the focus plot's layout changed (instead of
 * moving its 2D camera). While immersed the owner stays in the focus plot.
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
  private readonly deps: XRModeDeps;
  /** What the XR mode sent (debug pages: the browser test reads it, also when offline). */
  private readonly sent: ClientMsg[] = [];

  constructor(deps: XRModeDeps) {
    this.deps = deps;
    this.rig = new Rig(deps.renderer, deps.scene, deps.camera, deps.view);
    const debug = deps.params.get('debug') === '1';
    const ctx: XRContext = {
      renderer: deps.renderer,
      scene: deps.scene,
      camera: deps.camera,
      rig: this.rig,
      view: deps.view,
      media: deps.media,
      send: (msg) => {
        if (debug && msg.type !== 'xr_debug') {
          this.sent.push(msg);
          if (this.sent.length > SENT_LOG) this.sent.splice(0, this.sent.length - SENT_LOG);
        }
        return deps.send(msg);
      },
      feed: deps.feed,
      surfaces: new Set(),
      // replaced right below (the presence layer needs the context itself)
      presence: { pointAt: () => undefined, beginTalk: () => undefined, endTalk: () => undefined, gesture: () => undefined, facing: null },
      params: deps.params,
      debug,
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
    // update order: input -> interaction -> rig -> view (quality, light) -> presence -> audio -> labels/panel -> sky -> hands -> telemetry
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
    const view = this.deps.view;
    const input = this.input;
    const sent = this.sent;
    const round = (n: number) => Number(n.toFixed(3));
    return {
      get frames() {
        return frames();
      },
      pose: () => {
        const p = rig.headPosition(new THREE.Vector3());
        const plot = view.focusView();
        const local = plot ? plot.toLocal(p, new THREE.Vector3()) : null;
        return {
          position: [round(p.x), round(p.y), round(p.z)],
          plot: plot ? [...plot.id] : null,
          local: local ? [round(local.x), round(local.y), round(local.z)] : null,
          yaw: round(rig.headYaw()),
          area: rig.area(),
          posed: rig.posed,
          // eye height above the rig's floor, the rig itself, and the camera's clipping planes
          eye: round(camera.position.y),
          rig: [round(rig.group.position.x), round(rig.group.position.y), round(rig.group.position.z), round(rig.group.rotation.y)],
          clip: [camera.near, camera.far],
        };
      },
      get lastPointer() {
        return input.lastPointer;
      },
      get lastHit() {
        return input.lastHit;
      },
      /** Client messages the XR mode sent (or tried to: offline nothing goes out), oldest first. */
      sent: (type?: string) => sent.filter((m) => !type || m.type === type).map((m) => structuredClone(m)),
      sky: () => this.sky.version,
      quality: () => this.stageControl.quality,
    };
  }

  /** The focus plot's layout changed (rebuilt, replaced, reset): the modules drop what they cached from it. */
  layoutChanged(): void {
    for (const m of this.modules) this.safely(() => m.layoutChanged?.());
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
 * The world view while immersed: the XR runtime quality (with its frame
 * budget, including the characters' outlines and shadows), the house's roof
 * on as a ceiling, a close view of the focus plot only (no neighbours, no
 * map), the light blend and the characters' "away" tags from the area the
 * owner stands in, point sprites sized for the eye's viewport. The page
 * restores its own view blend, view and pixel scale when the session ends
 * (`main.ts`); the characters are drawn in full again.
 */
class XRStageControl implements XRModule {
  /** The runtime quality while immersed (null outside a session). */
  quality: XRQuality | null = null;
  private readonly budget: XRFrameBudget;
  private blend = -1;
  private target = 0;
  private applied = -1;
  private area: string | null = null;
  private pixelScaled = false;
  /** Seconds until the characters are checked again (models still loading). */
  private charactersIn = 0;

  constructor(private readonly ctx: XRContext) {
    this.budget = new XRFrameBudget((median, reference) => {
      const q = this.quality;
      const step = q ? stepDownXR(q) : null;
      if (!q || !step) return false;
      console.info(`[quality] XR frames are slow (median ${median.toFixed(1)} ms, display ${reference.toFixed(1)} ms): ${step}`);
      this.ctx.view.setQuality(q);
      this.drawCharacters(q.outlines, q.characterShadows);
      return true;
    });
  }

  start(session: XRSession): void {
    this.quality = xrQuality(QUALITY);
    this.apply();
    this.blend = -1;
    this.applied = -1;
    this.area = null;
    this.budget.start(performance.now(), session.frameRate);
  }

  end(): void {
    this.budget.stop();
    this.quality = null;
    const view = this.ctx.view;
    view.setRoofOverride(null);
    view.setQuality(QUALITY);
    this.drawCharacters(true, true);
  }

  layoutChanged(): void {
    if (!this.quality) return;
    // a rebuilt house starts from the page's quality: take the XR one back (the blend and the view too)
    this.apply();
    this.applied = -1;
    this.area = null;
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
    const view = this.ctx.view;
    if (!this.pixelScaled) {
      // fireflies: point size scales with half the eye's viewport height (known from the first posed frame)
      const eye = this.ctx.renderer.xr.getCamera().cameras[0] as (THREE.PerspectiveCamera & { viewport?: THREE.Vector4 }) | undefined;
      if (eye?.viewport && eye.viewport.w > 0) {
        view.setPixelScale(eye.viewport.w / 2);
        this.pixelScaled = true;
      }
    }
    // the light of the area the owner is in (its view's blend: the house's studio 0, its garden 1)
    const area = this.ctx.rig.area();
    if (area !== this.area) {
      this.area = area;
      const v = area ? view.focusView()?.views()[area] : undefined;
      if (v) this.target = v.blend ?? 0;
      view.setView(area);
    }
    const target = this.target;
    this.blend = this.blend < 0 ? target : this.blend + (target - this.blend) * (1 - Math.exp(-2.5 * dt));
    if (Math.abs(this.blend - target) < 0.005) this.blend = target;
    if (Math.abs(this.blend - this.applied) > 0.01 || (this.blend === target && this.applied !== target)) {
      this.applied = this.blend;
      // a close view of the focus plot: no neighbours, no map boards
      view.setViewBlend(this.blend, 0, 0);
    }
  }

  private apply(): void {
    const view = this.ctx.view;
    if (this.quality) view.setQuality(this.quality);
    view.setRoofOverride(1);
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
