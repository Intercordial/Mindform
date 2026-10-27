// Export: the board as a standalone SVG (title and legend included) and as a PNG rasterized through a
// canvas (same-origin SVG -> image). When the page cannot download (an Artifact sandbox blocks it), the SVG
// text is shown in a copyable box instead.
import { esc } from './dom.ts';
import type { Rect } from './layout.ts';
import type { Palette } from './theme.ts';

export interface LegendItem {
  label: string;
  color: string;
  dashed?: boolean;
}

export interface ExportSource {
  defs: SVGDefsElement;
  world: SVGGElement;
  bounds: Rect;
}

const FONT = '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif';

/** The board as SVG markup: a canvas-coloured background, the title in the gradient, the legend bottom-left. */
export function boardSvg(src: ExportSource, title: string, legend: LegendItem[], p: Palette): string {
  const ser = new XMLSerializer();
  const pad = 28;
  const titleH = 44;
  const legendH = legend.length ? 18 * Math.ceil(legend.length / 4) + 16 : 0;
  const w = Math.ceil(src.bounds.w + 2 * pad);
  const h = Math.ceil(src.bounds.h + 2 * pad + titleH + legendH);
  const world = src.world.cloneNode(true) as SVGGElement;
  world.setAttribute('transform', `translate(${pad - src.bounds.x},${pad + titleH - src.bounds.y})`);
  let legendMarkup = '';
  legend.forEach((it, i) => {
    const x = pad + (i % 4) * Math.ceil((w - 2 * pad) / 4);
    const y = h - legendH + 8 + Math.floor(i / 4) * 18;
    legendMarkup += `<rect x="${x}" y="${y}" width="12" height="12" rx="3" fill="${it.dashed ? 'none' : esc(it.color)}" stroke="${esc(it.color)}" stroke-width="1.5"${it.dashed ? ' stroke-dasharray="3 2"' : ''}/>`;
    legendMarkup += `<text x="${x + 18}" y="${y + 10}" font-family="${esc(FONT)}" font-size="11" fill="${esc(p.muted)}">${esc(it.label)}</text>`;
  });
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">` +
    `<defs><linearGradient id="title-grad" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="${esc(p.gradient[0])}"/><stop offset=".5" stop-color="${esc(p.gradient[1])}"/><stop offset="1" stop-color="${esc(p.gradient[2])}"/></linearGradient>` +
    ser.serializeToString(src.defs).replace(/^<defs[^>]*>|<\/defs>$/g, '') +
    `</defs>` +
    `<rect width="${w}" height="${h}" fill="${esc(p.canvas)}"/>` +
    `<text x="${pad}" y="${pad + 16}" font-family="${esc(FONT)}" font-size="17" font-weight="600" fill="url(#title-grad)">${esc(title)}</text>` +
    ser.serializeToString(world) +
    legendMarkup +
    `</svg>`
  );
}

/** Try a download; false when the page cannot (sandboxed) — the caller then shows the text. */
export function download(name: string, blob: Blob): boolean {
  try {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.rel = 'noopener';
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    return !sandboxed();
  } catch {
    return false;
  }
}

export function sandboxed(): boolean {
  // an Artifact (and most iframes without allow-downloads) cannot download
  try {
    return window.self !== window.top;
  } catch {
    return true;
  }
}

export function svgToPng(svg: string, scale = 2): Promise<Blob> {
  return new Promise((resolve, reject) => {
    const m = /width="(\d+(?:\.\d+)?)" height="(\d+(?:\.\d+)?)"/.exec(svg);
    const w = m ? Number(m[1]) : 1200;
    const h = m ? Number(m[2]) : 800;
    const url = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml;charset=utf-8' }));
    const img = new Image();
    img.onload = () => {
      try {
        const c = document.createElement('canvas');
        c.width = Math.round(w * scale);
        c.height = Math.round(h * scale);
        const ctx = c.getContext('2d');
        if (!ctx) throw new Error('no 2d context');
        ctx.scale(scale, scale);
        ctx.drawImage(img, 0, 0);
        c.toBlob((b) => (b ? resolve(b) : reject(new Error('rasterization failed'))), 'image/png');
      } catch (e) {
        reject(e instanceof Error ? e : new Error(String(e)));
      } finally {
        URL.revokeObjectURL(url);
      }
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error('the SVG could not be rasterized'));
    };
    img.src = url;
  });
}
