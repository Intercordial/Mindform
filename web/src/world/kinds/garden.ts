import * as THREE from 'three';
import type { PlotElement } from '../../protocol';
import { buildKoto } from '../garden';
import { buildLanterns } from '../lanterns';
import { toon } from '../materials';
import { QUALITY } from '../quality';
import { buildRoomShell } from '../room';
import { shiftShape, type PickShape } from '../pick';
import { buildSakura } from '../sakura';
import type { KindContext, KindRenderer } from './types';

/**
 * Kinds that belong to Sora's house: the scene (`std/spring_garden`), the
 * studio shell (`std/room`) and the garden's parts. In a plot with the house
 * site, the cherry, pond, lanterns and koto bind to the site's handles for
 * state, events and look-at points and draw nothing themselves (the site
 * draws them where the house plan puts them). Elsewhere they stand alone.
 */

const num = (v: unknown, fallback: number): number => (typeof v === 'number' && Number.isFinite(v) ? v : fallback);
const UP = new THREE.Vector3(0, 1, 0);

/** The area the site's garden is in (its ambient effects play there only). */
function gardenArea(ctx: KindContext): string | null {
  return ctx.info.elements.find((e) => e.kind === 'std/spring_garden@1')?.area ?? null;
}

/** The site's pick shapes of a part (site frame) in the plot frame. */
function sitePick(shapes: PickShape[], ctx: KindContext): PickShape[] {
  const o = ctx.siteOrigin;
  return shapes.map((s) => shiftShape(s, o.x, o.y, o.z));
}

function place(obj: THREE.Object3D, el: PlotElement, ctx: KindContext): THREE.Vector3 {
  const pos = ctx.toPlot(el.pos);
  obj.position.copy(pos);
  obj.rotation.y = THREE.MathUtils.degToRad(el.yaw);
  obj.name = `element:${el.id}`;
  return pos;
}

/** The scene itself is built by the plot view from this element; nothing to draw here. */
const springGarden: KindRenderer = (el, ctx) => ({ object: null, anchor: ctx.toPlot(el.pos).add(new THREE.Vector3(0, 1, 0)) });

/** The studio shell: the site draws it; a room elsewhere is a shell of its own with a door at its window. */
const room: KindRenderer = (el, ctx) => {
  const size = el.params.size;
  // the vocabulary bounds a room to 0.5..64 m a side
  const side = (v: unknown, d: number) => THREE.MathUtils.clamp(num(v, d), 0.5, 64);
  const s: [number, number, number] =
    Array.isArray(size) && size.length === 3 ? [side(size[0], 6.4), side(size[1], 2.8), side(size[2], 5.2)] : [6.4, 2.8, 5.2];
  if (ctx.site?.room) return { object: null, anchor: ctx.site.room.focus.clone().add(ctx.siteOrigin) };
  // (a room of its own is not pickable as a whole: its box would stop every ray inside it)
  const win = ctx.info.elements.find((e) => e.area === el.area && e.kind === 'std/window@1');
  const doorX = win ? ctx.toPlot(win.pos).sub(ctx.toPlot(el.pos)).applyAxisAngle(UP, -THREE.MathUtils.degToRad(el.yaw)).x : null;
  const shell = buildRoomShell(s, doorX);
  const pos = place(shell.group, el, ctx);
  return { object: shell.group, merge: false, pick: [], anchor: shell.focus.clone().add(pos), dispose: () => shell.dispose() };
};

const cherry: KindRenderer = (el, ctx) => {
  if (ctx.site) return { object: null, pick: sitePick(ctx.site.shapes.cherry, ctx), anchor: ctx.site.anchors.cherry.clone().add(ctx.siteOrigin) };
  const height = Math.max(1.5, Math.min(8, num(el.params.height, 4.2)));
  const radius = Math.max(1, Math.min(5, num(el.params.radius, 2.6)));
  const tree = buildSakura({ x: 0, z: 0, groundY: 0, height, radius, seed: Math.round(num(el.params.seed, 7)), density: 0.6 * QUALITY.blossomDensity });
  const pos = place(tree.group, el, ctx);
  return {
    object: tree.group,
    merge: false,
    // the trunk and the crown (as the house's cherry): the ground under the branches stays reachable
    pick: [
      { type: 'cylinder', base: pos.clone(), r: tree.trunkRadius + 0.06, h: height * 0.5 },
      { type: 'sphere', centre: pos.clone().add(new THREE.Vector3(0, height * 0.7, 0)), r: radius * 0.55 },
    ],
    footprint: { r: tree.trunkRadius + 0.15 },
    anchor: pos.clone().add(new THREE.Vector3(0, height * 0.45, 0)),
    setSky(d, _top, _low, sunDir, sunColor) {
      tree.uniforms.uNight.value = (1 - THREE.MathUtils.smoothstep(d, 0.08, 0.5)) * 0.16;
      tree.uniforms.uSunDir.value.copy(sunDir);
      tree.uniforms.uSunColor.value.copy(sunColor).multiplyScalar(THREE.MathUtils.smoothstep(d, 0.05, 0.4));
    },
  };
};

const pond: KindRenderer = (el, ctx) => {
  const site = ctx.site;
  if (site) {
    return {
      object: null,
      pick: sitePick(site.shapes.pond, ctx),
      anchor: site.anchors.pond.clone().add(ctx.siteOrigin),
      event(effect, at) {
        if (effect !== 'feed') return null;
        site.feed(at ? at.clone().sub(ctx.siteOrigin) : undefined);
        return ['feed', 3.5];
      },
    };
  }
  // a plain pond: still water in a ring of stones
  const g = new THREE.Group();
  const water = new THREE.Mesh(new THREE.CircleGeometry(1, 40), toon('#4f8a8f'));
  water.rotation.x = -Math.PI / 2;
  water.scale.set(2.8, 2.1, 1);
  water.position.y = 0.03;
  water.receiveShadow = true;
  const rim = new THREE.Mesh(new THREE.TorusGeometry(1, 0.08, 6, 40), toon('#a7a39a'));
  rim.rotation.x = -Math.PI / 2;
  rim.scale.set(2.85, 2.15, 1);
  rim.position.y = 0.04;
  g.add(water, rim);
  const pos = place(g, el, ctx);
  // pointing (XR): the water's ellipse, in the pond's own (turned) frame
  const yaw = g.rotation.y;
  const c = Math.cos(yaw);
  const sn = Math.sin(yaw);
  const water_: PickShape = {
    type: 'surface',
    y: pos.y + 0.03,
    inside: (x, z) => {
      const dx = x - pos.x;
      const dz = z - pos.z;
      const lx = dx * c - dz * sn;
      const lz = dx * sn + dz * c;
      return (lx / 2.8) ** 2 + (lz / 2.1) ** 2 <= 1;
    },
  };
  return { object: g, pick: [water_], anchor: pos.clone(), event: (effect) => (effect === 'feed' ? ['feed', 3.5] : null) };
};

const lantern: KindRenderer = (el, ctx) => {
  const site = ctx.site;
  if (site) {
    return {
      object: null,
      pick: sitePick(site.shapes.lanterns, ctx),
      anchor: site.anchors.lanterns.clone().add(ctx.siteOrigin),
      setState(s, o) {
        if (typeof s.lit === 'boolean') site.setLanterns(s.lit, o.instant);
      },
      activityFor: (s) => (s.lit === true ? ['light', 3] : null),
    };
  }
  const l = buildLanterns([{ kind: 'kasuga', x: 0, y: 0, z: 0, yaw: 0, scale: 1, drop: 0.4 }]);
  const pos = place(l.group, el, ctx);
  return {
    object: l.group,
    merge: false,
    footprint: { r: 0.32 },
    anchor: l.fires[0].clone().applyAxisAngle(UP, THREE.MathUtils.degToRad(el.yaw)).add(pos),
    setState(s, o) {
      if (typeof s.lit === 'boolean') l.setLit(s.lit, o.instant);
    },
    activityFor: (s) => (s.lit === true ? ['light', 3] : null),
    // a neighbour seen from afar glows but lights nothing (point lights are dear)
    setLowDetail: (low) => l.setLowDetail(low),
    setSky: (d) => l.setDaylight(d),
    update: (dt) => l.update(dt),
  };
};

const koto: KindRenderer = (el, ctx) => {
  const site = ctx.site;
  if (site) {
    return { object: null, instrument: 'koto', pick: sitePick(site.shapes.koto, ctx), anchor: site.anchors.koto.clone().add(ctx.siteOrigin), setPlaying: (on) => site.setKotoPlaying(on) };
  }
  const k = buildKoto();
  const pos = place(k.group, el, ctx);
  return {
    object: k.group,
    merge: false,
    instrument: 'koto',
    footprint: { hx: 0.13, hz: 0.91 },
    anchor: pos.clone().add(new THREE.Vector3(0, 0.3, 0)),
    setPlaying: (on) => (k.notes.playing = on),
    update: (dt) => k.notes.update(dt),
  };
};

/** Small happenings of an area: the garden shows their effects (petals, a koi, a bird, the chime). */
const ambient: KindRenderer = (el, ctx) => {
  const site = ctx.site;
  const where = gardenArea(ctx);
  return {
    object: null,
    event(effect) {
      if (site && el.area === where) site.ambient(effect);
      return null;
    },
  };
};

export const GARDEN_KINDS: Record<string, KindRenderer> = {
  'std/spring_garden': springGarden,
  'std/room': room,
  'std/weeping_cherry': cherry,
  'std/koi_pond': pond,
  'std/stone_lantern': lantern,
  'std/koto': koto,
  'std/ambient': ambient,
};

