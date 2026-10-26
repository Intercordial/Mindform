import * as THREE from 'three';
import type { Footprint } from './furniture';

/**
 * Occupancy grid over the floors (studio, engawa, corridor, garden) with A*
 * and line-of-sight smoothing. Walkable surfaces are painted first, then
 * `build()` erodes them by the character radius; furniture footprints are
 * inflated by the same radius.
 */
export class NavGrid {
  private readonly cols: number;
  private readonly rows: number;
  /** 1 = walkable surface (before erosion). */
  private readonly walk: Uint8Array;
  private readonly blocked: Uint8Array;

  constructor(
    private readonly minX: number,
    private readonly minZ: number,
    width: number,
    depth: number,
    private readonly cell = 0.1,
    private readonly radius = 0.2,
  ) {
    this.cols = Math.ceil(width / cell);
    this.rows = Math.ceil(depth / cell);
    this.walk = new Uint8Array(this.cols * this.rows);
    this.blocked = new Uint8Array(this.cols * this.rows).fill(1);
  }

  /** Mark cells walkable (true) or not (false) by their centre; null keeps a cell as it is. */
  paint(fn: (x: number, z: number) => boolean | null): void {
    for (let r = 0; r < this.rows; r++) {
      for (let c = 0; c < this.cols; c++) {
        const v = fn(this.minX + (c + 0.5) * this.cell, this.minZ + (r + 0.5) * this.cell);
        if (v !== null) this.walk[r * this.cols + c] = v ? 1 : 0;
      }
    }
  }

  /** Erode the painted surfaces by the character radius (call once, before adding footprints). */
  build(): void {
    const k = Math.round(this.radius / this.cell);
    const offsets: [number, number][] = [];
    for (let dr = -k; dr <= k; dr++) for (let dc = -k; dc <= k; dc++) if (dc * dc + dr * dr <= k * k) offsets.push([dc, dr]);
    for (let r = 0; r < this.rows; r++) {
      for (let c = 0; c < this.cols; c++) {
        let ok = this.walk[r * this.cols + c] === 1;
        for (let i = 0; ok && i < offsets.length; i++) {
          const cc = c + offsets[i][0];
          const rr = r + offsets[i][1];
          if (cc < 0 || rr < 0 || cc >= this.cols || rr >= this.rows || !this.walk[rr * this.cols + cc]) ok = false;
        }
        this.blocked[r * this.cols + c] = ok ? 0 : 1;
      }
    }
  }

  /** Whether a floor point is walkable (after build). Points outside the grid read its edge cells (see `contains`). */
  isFree(x: number, z: number): boolean {
    const [c, r] = this.cellOf(x, z);
    return this.free(c, r);
  }

  /** Whether a floor point lies on the grid at all. */
  contains(x: number, z: number): boolean {
    return x >= this.minX && z >= this.minZ && x < this.minX + this.cols * this.cell && z < this.minZ + this.rows * this.cell;
  }

  /** The walkable point nearest to (x, z): the point itself when free, else the centre of the nearest free cell (y = 0). */
  nearestFreePoint(x: number, z: number, out: THREE.Vector3): THREE.Vector3 | null {
    if (this.contains(x, z) && this.isFree(x, z)) return out.set(x, 0, z);
    const [c0, r0] = this.cellOf(x, z);
    const f = this.nearestFree(c0, r0);
    return f ? out.set(this.minX + (f[0] + 0.5) * this.cell, 0, this.minZ + (f[1] + 0.5) * this.cell) : null;
  }

  /** Block a footprint placed at (x, z) with yaw (radians). */
  addFootprint(fp: Footprint, x: number, z: number, yaw: number): void {
    const cos = Math.cos(yaw);
    const sin = Math.sin(yaw);
    const rad = this.radius;
    const reach = ('r' in fp ? fp.r : Math.hypot(Math.abs(fp.cx ?? 0) + fp.hx, Math.abs(fp.cz ?? 0) + fp.hz)) + rad + this.cell;
    const [c0, r0] = this.cellOf(x - reach, z - reach);
    const [c1, r1] = this.cellOf(x + reach, z + reach);
    for (let r = r0; r <= r1; r++) {
      for (let c = c0; c <= c1; c++) {
        const wx = this.minX + (c + 0.5) * this.cell - x;
        const wz = this.minZ + (r + 0.5) * this.cell - z;
        // to local frame (inverse yaw rotation)
        const lx = wx * cos - wz * sin;
        const lz = wx * sin + wz * cos;
        let inside: boolean;
        if ('r' in fp) inside = Math.hypot(lx, lz) < fp.r + rad;
        else {
          const dx = Math.max(0, Math.abs(lx - (fp.cx ?? 0)) - fp.hx);
          const dz = Math.max(0, Math.abs(lz - (fp.cz ?? 0)) - fp.hz);
          inside = Math.hypot(dx, dz) < rad;
        }
        if (inside) this.blocked[r * this.cols + c] = 1;
      }
    }
  }

  private cellOf(x: number, z: number): [number, number] {
    return [
      THREE.MathUtils.clamp(Math.floor((x - this.minX) / this.cell), 0, this.cols - 1),
      THREE.MathUtils.clamp(Math.floor((z - this.minZ) / this.cell), 0, this.rows - 1),
    ];
  }

  private centre(c: number, r: number): THREE.Vector3 {
    return new THREE.Vector3(this.minX + (c + 0.5) * this.cell, 0, this.minZ + (r + 0.5) * this.cell);
  }

  private free(c: number, r: number): boolean {
    return c >= 0 && r >= 0 && c < this.cols && r < this.rows && !this.blocked[r * this.cols + c];
  }

  /** The free cell nearest to cell (c0, r0) (itself when free), or null when nothing is free. */
  nearestFree(c0: number, r0: number): [number, number] | null {
    if (this.free(c0, r0)) return [c0, r0];
    for (let d = 1; d < Math.max(this.cols, this.rows); d++) {
      let best: [number, number] | null = null;
      let bestD = Infinity;
      for (let r = r0 - d; r <= r0 + d; r++) {
        for (let c = c0 - d; c <= c0 + d; c++) {
          if (Math.max(Math.abs(c - c0), Math.abs(r - r0)) !== d || !this.free(c, r)) continue;
          const dd = (c - c0) ** 2 + (r - r0) ** 2;
          if (dd < bestD) {
            bestD = dd;
            best = [c, r];
          }
        }
      }
      if (best) return best;
    }
    return null;
  }

  /**
   * Path from `from` to `to` (floor points). Start and goal may sit inside
   * inflated obstacles (zones are next to furniture); the path then leaves /
   * enters through the nearest free cell with a short straight segment.
   */
  findPath(from: THREE.Vector3, to: THREE.Vector3): THREE.Vector3[] {
    const goal = new THREE.Vector3(to.x, 0, to.z);
    const s0 = this.cellOf(from.x, from.z);
    const g0 = this.cellOf(to.x, to.z);
    const s = this.nearestFree(s0[0], s0[1]);
    const g = this.nearestFree(g0[0], g0[1]);
    if (!s || !g) return [goal];
    const cells = this.astar(s, g);
    if (!cells) return [goal];
    const pts = cells.map(([c, r]) => this.centre(c, r));
    pts[0] = new THREE.Vector3(from.x, 0, from.z);
    pts.push(goal);
    return this.smooth(pts).slice(1);
  }

  private astar(s: [number, number], g: [number, number]): [number, number][] | null {
    const n = this.cols * this.rows;
    const gScore = new Float32Array(n).fill(Infinity);
    const came = new Int32Array(n).fill(-1);
    const closed = new Uint8Array(n);
    const start = s[1] * this.cols + s[0];
    const goal = g[1] * this.cols + g[0];
    const h = (i: number) => {
      const dc = Math.abs((i % this.cols) - g[0]);
      const dr = Math.abs(Math.floor(i / this.cols) - g[1]);
      return Math.max(dc, dr) + 0.414 * Math.min(dc, dr);
    };
    // small binary heap keyed by f
    const heap: [number, number][] = [];
    const push = (f: number, i: number) => {
      heap.push([f, i]);
      let k = heap.length - 1;
      while (k > 0) {
        const p = (k - 1) >> 1;
        if (heap[p][0] <= heap[k][0]) break;
        [heap[p], heap[k]] = [heap[k], heap[p]];
        k = p;
      }
    };
    const pop = (): number => {
      const top = heap[0];
      const last = heap.pop()!;
      if (heap.length) {
        heap[0] = last;
        let k = 0;
        for (;;) {
          const l = 2 * k + 1;
          const r = l + 1;
          let m = k;
          if (l < heap.length && heap[l][0] < heap[m][0]) m = l;
          if (r < heap.length && heap[r][0] < heap[m][0]) m = r;
          if (m === k) break;
          [heap[m], heap[k]] = [heap[k], heap[m]];
          k = m;
        }
      }
      return top[1];
    };
    gScore[start] = 0;
    push(h(start), start);
    while (heap.length) {
      const cur = pop();
      if (cur === goal) break;
      if (closed[cur]) continue;
      closed[cur] = 1;
      const cc = cur % this.cols;
      const cr = Math.floor(cur / this.cols);
      for (let dr = -1; dr <= 1; dr++) {
        for (let dc = -1; dc <= 1; dc++) {
          if (!dc && !dr) continue;
          const nc = cc + dc;
          const nr = cr + dr;
          if (!this.free(nc, nr)) continue;
          if (dc && dr && (!this.free(cc + dc, cr) || !this.free(cc, cr + dr))) continue; // no corner cutting
          const ni = nr * this.cols + nc;
          const ng = gScore[cur] + (dc && dr ? 1.414 : 1);
          if (ng < gScore[ni]) {
            gScore[ni] = ng;
            came[ni] = cur;
            push(ng + h(ni), ni);
          }
        }
      }
    }
    if (came[goal] === -1 && goal !== start) return null;
    const out: [number, number][] = [];
    for (let i = goal; i !== -1; i = came[i]) out.push([i % this.cols, Math.floor(i / this.cols)]);
    return out.reverse();
  }

  /** Greedy string pulling: keep only waypoints needed for line of sight. */
  private smooth(pts: THREE.Vector3[]): THREE.Vector3[] {
    if (pts.length <= 2) return pts;
    const out = [pts[0]];
    let i = 0;
    while (i < pts.length - 1) {
      let j = pts.length - 1;
      while (j > i + 1 && !this.lineFree(pts[i], pts[j], i === 0, j === pts.length - 1)) j--;
      out.push(pts[j]);
      i = j;
    }
    return out;
  }

  private lineFree(a: THREE.Vector3, b: THREE.Vector3, lenientA: boolean, lenientB: boolean): boolean {
    const d = a.distanceTo(b);
    const steps = Math.ceil(d / (this.cell * 0.5));
    for (let k = 0; k <= steps; k++) {
      const t = k / steps;
      // endpoints may be inside inflated obstacles (zones hug furniture)
      if ((lenientA && t * d < 0.3) || (lenientB && (1 - t) * d < 0.3)) continue;
      const [c, r] = this.cellOf(a.x + (b.x - a.x) * t, a.z + (b.z - a.z) * t);
      if (!this.free(c, r)) return false;
    }
    return true;
  }
}
