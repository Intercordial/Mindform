import * as THREE from 'three';
import type { JsonObject, PlotElement, Vec3 } from '../../protocol';
import { plotDate } from '../../daylight';
import {
  buildBookshelf,
  buildCoffeeTable,
  buildComputer,
  buildFairyLights,
  buildFloorCushion,
  buildFloorLamp,
  buildKeyboardInstrument,
  buildMicStand,
  buildPlantTall,
  buildPoster,
  buildRug,
  buildSofa,
  buildWallClock,
  buildWallShelf,
  buildWindow,
  type Built,
} from '../furniture';
import { ownBoundsPick } from './pickbox';
import type { ElementInstance, KindContext, KindRenderer } from './types';

/** Look-at anchor per kind, in the element's own frame. */
const ANCHORS: Record<string, Vec3> = {
  'std/computer': [0, 0.95, -0.15],
  'std/window': [0, 1.35, -0.3],
  'std/bookshelf': [0, 1.15, 0.1],
  'std/keyboard_instrument': [0, 0.92, 0],
  'std/sofa': [0, 0.55, 0.1],
};

const num = (v: unknown, fallback: number): number => (typeof v === 'number' && Number.isFinite(v) ? v : fallback);

/**
 * Place a built piece at the element's position and yaw; anchor and footprint
 * come along, and a pick box (XR pointing) from the piece's own bounds unless
 * `pick` is false (flat or room-wide pieces that would stop rays to the floor).
 */
export function placeBuilt(el: PlotElement, ctx: KindContext, built: Built, anchor: Vec3 = [0, 0.8, 0], at?: THREE.Vector3, pick = true): ElementInstance {
  const pos = at ?? ctx.toPlot(el.pos);
  const yaw = THREE.MathUtils.degToRad(el.yaw);
  built.group.position.copy(pos);
  built.group.rotation.y = yaw;
  built.group.name = `element:${el.id}`;
  const a = new THREE.Vector3(...anchor).applyAxisAngle(new THREE.Vector3(0, 1, 0), yaw).add(pos);
  return { object: built.group, footprint: built.footprint, anchor: a, night: built.night, pick: pick ? ownBoundsPick(built.group, pos, yaw) : [] };
}

/** Furniture with no state: just the builder (`pick` false: nothing a ray stops at). */
const still =
  (build: (el: PlotElement) => Built, pick = true): KindRenderer =>
  (el, ctx) =>
    placeBuilt(el, ctx, build(el), ANCHORS[el.kind.split('@')[0]], undefined, pick);

function computer(el: PlotElement, ctx: KindContext): ElementInstance {
  const built = buildComputer();
  const inst = placeBuilt(el, ctx, built, ANCHORS['std/computer']);
  const screen = built.screen!;
  screen.setUtcOffset(ctx.info.utc_offset);
  return { ...inst, setState: (s) => screen.setState(s), update: (dt) => screen.update(dt) };
}

/** The sliding garden door: open by state, and for a moment while someone walks through. */
function window_(el: PlotElement, ctx: KindContext): ElementInstance {
  const built = buildWindow();
  const inst = placeBuilt(el, ctx, built, ANCHORS['std/window']);
  const door = built.door!;
  let open = false;
  let passing = false;
  let k = 0;
  const yaw = THREE.MathUtils.degToRad(el.yaw);
  // the centre of the opening, in the wall (the element stands at the wall's room-side face)
  const centre = new THREE.Vector3(0, 0, -0.07).applyAxisAngle(new THREE.Vector3(0, 1, 0), yaw).add(ctx.toPlot(el.pos));
  return {
    ...inst,
    door: centre,
    // the glass stops rays only while it is shut
    pickActive: () => k < 0.5,
    setState(s) {
      if (typeof s.open === 'boolean') open = s.open;
    },
    setPassing(p) {
      passing = p;
    },
    update(dt) {
      const target = open || passing ? 1 : 0;
      if (k === target) return;
      k = target > k ? Math.min(target, k + dt * 1.6) : Math.max(target, k - dt * 1.1);
      door.setOpen(k * k * (3 - 2 * k));
    },
  };
}

function keyboard(el: PlotElement, ctx: KindContext): ElementInstance {
  const built = buildKeyboardInstrument();
  const inst = placeBuilt(el, ctx, built, ANCHORS['std/keyboard_instrument']);
  const notes = built.notes!;
  let byState = false;
  let byPlay = false;
  return {
    ...inst,
    instrument: 'piano',
    setState(s: JsonObject) {
      if (typeof s.playing === 'boolean') byState = s.playing;
      notes.playing = byState || byPlay;
    },
    setPlaying(on) {
      byPlay = on;
      notes.playing = byState || byPlay;
    },
    update: (dt) => notes.update(dt),
  };
}

function wallClock(el: PlotElement, ctx: KindContext): ElementInstance {
  const built = buildWallClock();
  const inst = placeBuilt(el, ctx, built);
  built.clock?.draw(plotDate(ctx.info.utc_offset)); // the plot's time, as its light
  let acc = 0;
  return {
    ...inst,
    update(dt) {
      acc += dt;
      if (acc > 10) {
        acc = 0;
        built.clock?.draw(plotDate(ctx.info.utc_offset));
      }
    },
  };
}

/**
 * Fairy lights run along the room's back and left walls: in a room they take
 * its size and centre (only their height is the element's); elsewhere a
 * string of `span` metres hangs along the element's x axis.
 */
function fairyLights(el: PlotElement, ctx: KindContext): ElementInstance {
  const room = ctx.info.elements.find((e) => e.area === el.area && e.kind === 'std/room@1');
  const size = room?.params.size;
  if (room && Array.isArray(size) && size.length === 3) {
    const [w, h, d] = size.map((v) => num(v, 1));
    const centre = ctx.toPlot(room.pos);
    centre.y = ctx.toPlot(el.pos).y;
    const flat: PlotElement = { ...el, yaw: room.yaw };
    return placeBuilt(flat, ctx, buildFairyLights(new THREE.Vector3(w, h, d)), [0, 0, 0], centre, false);
  }
  const span = Math.max(0.5, Math.min(30, num(el.params.span, 3)));
  return placeBuilt(el, ctx, buildFairyLights(new THREE.Vector3(span, 0.5, 0.4)), [0, 0, 0], undefined, false);
}

export const FURNITURE: Record<string, KindRenderer> = {
  'std/computer': computer,
  'std/window': window_,
  'std/bookshelf': still(() => buildBookshelf()),
  'std/keyboard_instrument': keyboard,
  'std/sofa': still(() => buildSofa()),
  'std/rug': still(() => buildRug(), false),
  'std/coffee_table': still(() => buildCoffeeTable()),
  'std/floor_lamp': still(() => buildFloorLamp()),
  // seeds 0, 1 of the template are the M6 studio's plants 1, 2
  'std/plant_tall': still((el) => buildPlantTall(Math.round(num(el.params.seed, 0)) + 1)),
  'std/wall_clock': wallClock,
  'std/poster': still((el) => buildPoster(Math.round(num(el.params.variant, 0)))),
  'std/wall_shelf': still(() => buildWallShelf()),
  'std/fairy_lights': fairyLights,
  'std/floor_cushion': still(() => buildFloorCushion()),
  'std/mic_stand': still(() => buildMicStand()),
};
