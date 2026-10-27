/**
 * Daylight 0..1 from local clock time, the same curve as the world server
 * (src/mindform/world.py `daylight_at`): night before 5:00 and after 19:00,
 * cosine dawn 5-8, full day, cosine dusk 16-19. Used until the server sends time.
 */
export function daylightAt(d: Date): number {
  const h = d.getHours() + d.getMinutes() / 60;
  if (h < 5 || h >= 19) return 0;
  if (h < 8) return 0.5 - 0.5 * Math.cos((Math.PI * (h - 5)) / 3);
  if (h < 16) return 1;
  return 0.5 + 0.5 * Math.cos((Math.PI * (h - 16)) / 3);
}

/**
 * A Date whose local fields (getHours, getDay, …) read the time in a plot `offsetMin` minutes east of UTC, so the
 * clocks drawn in a plot (and the HUD) say its time, as its light does, wherever the viewer is. Without an offset:
 * the viewer's own time.
 */
export function plotDate(offsetMin: number | null | undefined, ms = Date.now()): Date {
  if (offsetMin === null || offsetMin === undefined || !Number.isFinite(offsetMin)) return new Date(ms);
  const t = new Date(ms + offsetMin * 60_000); // its UTC fields are the plot's
  return new Date(t.getUTCFullYear(), t.getUTCMonth(), t.getUTCDate(), t.getUTCHours(), t.getUTCMinutes(), t.getUTCSeconds());
}

/** The UTC offset in minutes an ISO time carries ("…+08:00", "…Z"), or null. */
export function isoOffset(iso: string): number | null {
  if (/Z$/i.test(iso)) return 0;
  const m = /([+-])(\d{2}):?(\d{2})$/.exec(iso);
  if (!m) return null;
  return (m[1] === '-' ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3]));
}

/** Backdrop colours around the diorama for a daylight value. */
export function backdropFor(d: number): { top: string; bottom: string; ink: string } {
  const stops = [
    { d: 0.0, top: [24, 27, 58], bottom: [58, 48, 92] },
    { d: 0.3, top: [120, 112, 170], bottom: [244, 190, 170] },
    { d: 0.65, top: [178, 204, 228], bottom: [240, 222, 226] },
    { d: 1.0, top: [196, 219, 236], bottom: [241, 230, 236] },
  ];
  let i = 0;
  while (i < stops.length - 2 && d > stops[i + 1].d) i++;
  const a = stops[i];
  const b = stops[i + 1];
  const t = Math.min(1, Math.max(0, (d - a.d) / (b.d - a.d)));
  const mix = (x: number[], y: number[]) => `rgb(${x.map((v, k) => Math.round(v + (y[k] - v) * t)).join(' ')})`;
  return { top: mix(a.top, b.top), bottom: mix(a.bottom, b.bottom), ink: d < 0.3 ? '#f4f1fb' : '#2b2a4c' };
}
