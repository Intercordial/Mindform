import * as THREE from 'three';
import { parsePlayChannel } from '../media/channels';
import type { XRContext, XRModule } from './types';

/** Distance model (docs/design/XR.md §9): linear from 1.5 m to silence at 14 m. */
const REF_DISTANCE = 1.5;
const MAX_DISTANCE = 14;
const ROLLOFF = 1;
/** Voices are a little louder in front of the speaker: inner / outer cone (degrees) and the gain outside. */
const CONE_INNER = 200;
const CONE_OUTER = 320;
const CONE_OUTER_GAIN = 0.4;
/** Sources in another area than the owner (through a wall or a door) are quieter. */
const OTHER_AREA_GAIN = 0.35;
const AREA_GAIN_TAU = 0.25;
/** Voice height relative to the head bone (about the mouth). */
const MOUTH_ABOVE_HEAD = 0.05;
/** The instruments' route channels (`playChannel`) and the ambient sounds (InstrumentPlayer). */
const AMBIENT = new Set(['wind_chime', 'bird']);

interface Source {
  channel: string;
  kind: 'voice' | 'instrument' | 'ambient';
  /** What the speech player's route feeds (speech after the lip-sync analyser, instruments after their gain). */
  input: GainNode;
  audio: THREE.PositionalAudio;
  /** The area gain last asked for (1 or OTHER_AREA_GAIN). */
  areaGain: number;
}

/**
 * Spatial audio while immersed: the speech player's output is routed into one
 * `PositionalAudio` per channel (HRTF, linear distance falloff), placed at the
 * speaking character's head (speech is routed by its speaker, whatever queue
 * it waited in), the element being played, or where an ambient effect of the
 * focus plot happened; the listener rides on the XR camera. The page's
 * AudioContext is shared with three (one context). Also a watchdog that
 * resumes the context when visionOS suspends it (three#27779).
 */
export class XRAudio implements XRModule {
  private listener: THREE.AudioListener | null = null;
  private readonly sources = new Map<string, Source>();
  /** The same sources as an array (per-frame loop without iterator allocations). */
  private list: Source[] = [];
  private session: XRSession | null = null;
  private watched: AudioContext | null = null;
  private presenting = false;
  private ownerArea = '';
  /** Instrument positions (render frame) by channel, for the current plots (cleared on a new layout). */
  private readonly anchors = new Map<string, THREE.Vector3 | null>();

  constructor(private readonly ctx: XRContext) {}

  start(session: XRSession): void {
    this.presenting = true;
    this.session = session;
    // a pinch is a user gesture: the moment to bring a suspended context back
    session.addEventListener('selectstart', this.resume);
    this.setup();
    this.resume();
  }

  end(): void {
    this.presenting = false;
    this.session?.removeEventListener('selectstart', this.resume);
    this.session = null;
    this.watched?.removeEventListener('statechange', this.onState);
    this.watched = null;
    if (!this.listener) return;
    // back to the speakers first: what is playing now moves over without a gap
    this.ctx.media.player.setRoute(null);
    for (const s of this.sources.values()) {
      s.audio.disconnect();
      s.audio.gain.disconnect();
      s.input.disconnect();
      s.audio.removeFromParent();
    }
    this.sources.clear();
    this.list = [];
    this.listener.gain.disconnect();
    this.listener.removeFromParent();
    this.listener = null;
  }

  layoutChanged(): void {
    this.anchors.clear();
  }

  update(): void {
    if (!this.presenting) return;
    // sound may be turned on only now (the panel's button)
    if (!this.listener && !this.setup()) return;
    this.ownerArea = this.ctx.rig.area();
    for (let i = 0; i < this.list.length; i++) this.place(this.list[i]);
  }

  /** Listener and route, once the page has an AudioContext (sound on). */
  private setup(): boolean {
    const player = this.ctx.media.player;
    const ac = player.context;
    if (!ac) return false;
    // one context: three's audio objects must use the speech player's
    THREE.AudioContext.setContext(ac);
    const listener = new THREE.AudioListener();
    rampOnlyWhenRunning(listener);
    this.ctx.camera.add(listener);
    this.listener = listener;
    this.ownerArea = this.ctx.rig.area();
    player.setRoute((channel) => this.inputFor(channel));
    this.watched = ac;
    ac.addEventListener('statechange', this.onState);
    return true;
  }

  private inputFor(channel: string): AudioNode | null {
    const listener = this.listener;
    if (!listener) return null;
    let s = this.sources.get(channel);
    if (!s) {
      const kind = parsePlayChannel(channel) ? 'instrument' : AMBIENT.has(channel) ? 'ambient' : 'voice';
      const ac = listener.context;
      const input = ac.createGain();
      const audio = new THREE.PositionalAudio(listener);
      rampOnlyWhenRunning(audio);
      audio.name = `xr-audio:${channel}`;
      audio.setDistanceModel('linear');
      audio.setRefDistance(REF_DISTANCE);
      audio.setMaxDistance(MAX_DISTANCE);
      audio.setRolloffFactor(ROLLOFF);
      audio.panner.panningModel = 'HRTF';
      if (kind === 'voice') audio.setDirectionalCone(CONE_INNER, CONE_OUTER, CONE_OUTER_GAIN);
      audio.setNodeSource(input);
      this.ctx.scene.add(audio);
      // an ambient sound the plot does not place: the middle of its first view
      if (kind === 'ambient') {
        const first = Object.values(this.ctx.view.focusView()?.views() ?? {})[0];
        if (first) audio.position.copy(first.focus);
      }
      s = { channel, kind, input, audio, areaGain: 1 };
      this.sources.set(channel, s);
      this.list.push(s);
      this.place(s);
      // start where it is (the per-frame updates ramp from the previous position)
      const p = audio.position;
      const panner = audio.panner;
      if (panner.positionX) {
        panner.positionX.value = p.x;
        panner.positionY.value = p.y;
        panner.positionZ.value = p.z;
      } else panner.setPosition(p.x, p.y, p.z);
    } else if (s.kind === 'ambient') {
      this.place(s); // the effect that starts now: its place
    }
    return s.input;
  }

  /** Put a source where its sound comes from; quieter when that is in another area (or plot) than the owner. */
  private place(s: Source): void {
    const { view } = this.ctx;
    const audio = s.audio;
    if (s.kind === 'voice') {
      const av = view.avatarOf(s.channel);
      if (av) {
        av.getHeadAnchor(audio.position, MOUTH_ABOVE_HEAD);
        audio.rotation.set(0, av.root.rotation.y, 0); // the cone faces where she faces
      } else {
        // a speaker who is not drawn (a window, a stranger past the figure budget): beside the owner
        this.ctx.rig.headPosition(audio.position);
      }
    } else if (s.kind === 'instrument') {
      const at = this.instrumentAt(s.channel);
      if (at) audio.position.copy(at);
    } else {
      // where the house says it happens (the chime under the eave, the bird's perch); else it stays where it started
      const at = view.focusView()?.soundAt(s.channel);
      if (at) audio.position.copy(at);
    }
    const p = audio.position;
    const plot = view.focusView();
    const same = !!plot && plot.containsXZ(p.x, p.z) && (plot.areaAt(p.x, p.z) ?? '') === this.ownerArea;
    const target = same ? 1 : OTHER_AREA_GAIN;
    if (target !== s.areaGain) {
      s.areaGain = target;
      s.input.gain.setTargetAtTime(target, s.input.context.currentTime, AREA_GAIN_TAU);
    }
  }

  /** The element being played (named, else the plot's first with that instrument), render frame. */
  private instrumentAt(channel: string): THREE.Vector3 | null {
    if (this.anchors.has(channel)) return this.anchors.get(channel) ?? null;
    const c = parsePlayChannel(channel);
    const view = this.ctx.view;
    const plot = c?.plot ? view.plots.get(c.plot) : view.focusView();
    const el = c && plot ? plot.instrumentElement(c.element || undefined, c.instrument) : null;
    const at = el && plot ? plot.anchor(el) : null;
    this.anchors.set(channel, at);
    return at;
  }

  /** visionOS may suspend (or "interrupt") the context when the session starts or later. */
  private readonly onState = (): void => {
    const ac = this.watched;
    if (ac && (ac.state === 'suspended' || (ac.state as string) === 'interrupted')) this.resume();
  };

  private readonly resume = (): void => {
    const ac = this.ctx.media.player.context;
    if (!this.presenting || !ac || !this.ctx.media.player.enabled || ac.state === 'running' || ac.state === 'closed') return;
    void ac.resume().catch(() => undefined);
  };
}

/**
 * three schedules a position/orientation ramp on every matrix update (the
 * listener rides on the camera: several per frame). Only a running context
 * prunes past ramps, so while visionOS keeps it suspended they would pile up
 * without bound: then only the matrices are updated. (The first ramp after a
 * resume spans the pause, but the next frame's ramps come before its end.)
 */
function rampOnlyWhenRunning(o: THREE.AudioListener | THREE.PositionalAudio): void {
  const update = o.updateMatrixWorld.bind(o);
  o.updateMatrixWorld = (force?: boolean) => {
    if (o.context.state === 'running') update(force);
    else THREE.Object3D.prototype.updateMatrixWorld.call(o, force);
  };
}
