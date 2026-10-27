import * as THREE from 'three';
import { Kit, mergeStatic } from './kit';
import { PALETTE as P, toon, toonRamp } from './materials';
import { DOOR } from './plan';
import { floorTexture, wallpaperTexture } from './textures';

/**
 * The studio's shell (`std/room@1`): slab, floor, the back and left walls with
 * wainscot and rails, cut away on the viewer's sides like a diorama. The back
 * wall has the garden door's opening where the room's window element stands.
 * Furniture is drawn by its own kinds (world/kinds).
 */
export interface RoomShell {
  group: THREE.Group;
  size: THREE.Vector3;
  /** Point the camera orbits around (room frame). */
  focus: THREE.Vector3;
  dispose(): void;
}

/** `doorX`: x of the garden door in the room's frame (null: no door, a closed back wall). */
export function buildRoomShell(sizeIn: [number, number, number], doorX: number | null): RoomShell {
  const root = new THREE.Group();
  root.name = 'room-shell';
  const [W, H, D] = sizeIn;
  const size = new THREE.Vector3(W, H, D);
  const T = 0.14; // wall thickness
  const hw = W / 2;
  const hd = D / 2;

  const shell = new Kit();
  const slab = toon(P.slab);
  shell.box(W + T, 0.18, D + T, slab, -T / 2, -0.18, -T / 2, { cast: false });
  const floorMat = new THREE.MeshToonMaterial({ map: floorTexture(), gradientMap: toonRamp() });
  shell.plane(W, D, floorMat, 0, 0.001, 0, { rx: -Math.PI / 2, receive: true });

  // one wallpaper material for every wall piece: UVs are generated in world space at merge time
  const wallTex = wallpaperTexture(P.wallUpper);
  wallTex.repeat.set(1, 1);
  const wallpaper = new THREE.MeshToonMaterial({ map: wallTex, gradientMap: toonRamp() });
  wallpaper.userData.worldUV = 0.75;
  const lower = toon(P.wallLower);
  const trim = toon(P.trim);
  const rail = toon(P.rail);
  const top = toon(P.wallTop);
  const wainH = 0.75;

  // the garden door (the old window, now floor-length sliding glass) in the back wall
  const winX = doorX ?? 0;
  const winW = doorX === null ? 0 : DOOR.w;
  const winY1 = DOOR.h;
  const dl = winX - winW / 2;
  const dr = winX + winW / 2;
  const backZ = -hd - T / 2;
  const backPiece = (x0: number, x1: number, y0: number, y1: number, mat: THREE.Material) => {
    if (x1 - x0 < 1e-3 || y1 - y0 < 1e-3) return;
    shell.box(x1 - x0, y1 - y0, T, mat, (x0 + x1) / 2, y0, backZ);
  };
  backPiece(-hw - T, dl, wainH, H, wallpaper);
  backPiece(dr, hw, wainH, H, wallpaper);
  backPiece(dl, dr, winY1, H, wallpaper);
  // wainscot (lower panelling) for the back wall, either side of the door
  backPiece(-hw - T, dl, 0, wainH, lower);
  backPiece(dr, hw, 0, wainH, lower);
  // left wall
  const leftX = -hw - T / 2;
  shell.box(T, H - wainH, D + T, wallpaper, leftX, wainH, -T / 2);
  shell.box(T, wainH, D + T, lower, leftX, 0, -T / 2);
  // wall caps (the cut-away tops read as a diorama)
  shell.box(W + T, 0.02, T + 0.004, top, -T / 2, H, backZ, { cast: false });
  shell.box(T + 0.004, 0.02, D + T, top, leftX, H, -T / 2, { cast: false });
  // rails and skirting (interrupted by the door)
  const runs: [number, number][] = winW ? [[-hw, dl - 0.06], [dr + 0.06, hw]] : [[-hw, hw]];
  for (const [x0, x1] of runs) {
    if (x1 - x0 < 1e-3) continue;
    shell.box(x1 - x0, 0.03, 0.03, rail, (x0 + x1) / 2, wainH - 0.015, -hd + 0.015);
    shell.box(x1 - x0, 0.09, 0.02, trim, (x0 + x1) / 2, 0, -hd + 0.01);
  }
  shell.box(0.03, 0.03, D, rail, -hw + 0.015, wainH - 0.015, 0);
  shell.box(0.02, 0.09, D, trim, -hw + 0.01, 0, 0);
  // panel grooves on the wainscot
  for (let x = -hw + 0.4; x < hw; x += 0.4) {
    if (winW && x > dl - 0.1 && x < dr + 0.1) continue;
    shell.box(0.012, wainH - 0.12, 0.006, trim, x, 0.08, -hd + 0.003, { cast: false });
  }
  for (let z = -hd + 0.4; z < hd; z += 0.4) shell.box(0.006, wainH - 0.12, 0.012, trim, -hw + 0.003, 0.08, z, { cast: false });
  root.add(shell.group);

  // ---- merge static geometry by material (keeps draw calls low) ----------------
  mergeStatic(root);

  return {
    group: root,
    size,
    focus: new THREE.Vector3(-0.35, 0.85, -0.35),
    dispose() {
      root.traverse((o) => {
        const m = o as THREE.Mesh;
        if (m.isMesh) m.geometry.dispose();
      });
      root.removeFromParent();
    },
  };
}
