import * as THREE from 'three';
import type { AmbientEffect } from '../protocol';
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

const INSTRUMENT_KIND: Record<string, string> = { piano: 'keyboard_instrument', koto: 'koto' };
const AMBIENT: Record<string, AmbientEffect> = { wind_chime: 'wind_chime', bird: 'bird' };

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
 * speaking character's head, the instrument being played, or where an
 * ambient effect happened; the listener rides on the XR camera. The page's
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
  /** Instrument positions of the current stage (cleared when it is rebuilt). */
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

  stageChanged(): void {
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
      const kind = Object.hasOwn(INSTRUMENT_KIND, channel) ? 'instrument' : Object.hasOwn(AMBIENT, channel) ? 'ambient' : 'voice';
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

  /** Put a source where its sound comes from; quieter when that is in another area. */
  private place(s: Source): void {
    const { view } = this.ctx;
    const stage = view.stage;
    const audio = s.audio;
    if (s.kind === 'voice') {
      const av = view.avatarOf(s.channel);
      if (av) {
        av.getHeadAnchor(audio.position, MOUTH_ABOVE_HEAD);
        audio.rotation.set(0, av.root.rotation.y, 0); // the cone faces where she faces
      }
    } else if (s.kind === 'instrument') {
      const at = this.instrumentAt(s.channel);
      if (at) audio.position.copy(at);
    } else {
      // where the stage says it happens (the chime under the eave, the bird's perch), else the garden's middle
      const at = stage.soundAt(AMBIENT[s.channel]) ?? stage.views.garden?.focus ?? null;
      if (at) audio.position.copy(at);
    }
    const p = audio.position;
    const target = stage.areaAt(p.x, p.z) === this.ownerArea ? 1 : OTHER_AREA_GAIN;
    if (target !== s.areaGain) {
      s.areaGain = target;
      s.input.gain.setTargetAtTime(target, s.input.context.currentTime, AREA_GAIN_TAU);
    }
  }

  private instrumentAt(channel: string): THREE.Vector3 | null {
    if (this.anchors.has(channel)) return this.anchors.get(channel) ?? null;
    const { view } = this.ctx;
    const obj = view.layout.objects.find((o) => o.kind === INSTRUMENT_KIND[channel]);
    const at = (obj && view.stage.anchors.get(obj.id)) ?? null;
    this.anchors.set(channel, at ? at.clone() : null);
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
