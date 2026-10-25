import * as THREE from 'three';

function canvas(w: number, h: number): [HTMLCanvasElement, CanvasRenderingContext2D] {
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  return [c, c.getContext('2d')!];
}

function tex(c: HTMLCanvasElement, repeat?: [number, number]): THREE.CanvasTexture {
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  if (repeat) {
    t.wrapS = t.wrapT = THREE.RepeatWrapping;
    t.repeat.set(repeat[0], repeat[1]);
  }
  return t;
}

/** Deterministic PRNG so the room looks the same on every load. */
export function rng(seed: number): () => number {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Oak planks running along X; one texture tile covers 2 m x 2 m. */
export function floorTexture(): THREE.CanvasTexture {
  const [c, g] = canvas(512, 512);
  const r = rng(7);
  const rows = 12;
  const rowH = 512 / rows;
  for (let i = 0; i < rows; i++) {
    let x = -r() * 300;
    while (x < 512) {
      const len = 180 + r() * 220;
      const l = 64 + r() * 7;
      g.fillStyle = `hsl(${27 + r() * 4}, ${44 + r() * 8}%, ${l}%)`;
      g.fillRect(x, i * rowH, len, rowH);
      // grain
      g.globalAlpha = 0.07;
      for (let k = 0; k < 5; k++) {
        g.fillStyle = r() > 0.5 ? '#7a4f2c' : '#ffffff';
        g.fillRect(x, i * rowH + r() * rowH, len, 1 + r());
      }
      g.globalAlpha = 1;
      g.fillStyle = 'rgba(90,55,30,0.35)';
      g.fillRect(x, i * rowH, 1.5, rowH);
      x += len;
    }
    g.fillStyle = 'rgba(90,55,30,0.28)';
    g.fillRect(0, i * rowH, 512, 1.5);
  }
  return tex(c, [3.2, 2.6]);
}

/** Soft wallpaper: faint vertical pinstripes with tiny dots. */
export function wallpaperTexture(base: string): THREE.CanvasTexture {
  const [c, g] = canvas(256, 256);
  g.fillStyle = base;
  g.fillRect(0, 0, 256, 256);
  g.fillStyle = 'rgba(255,255,255,0.35)';
  for (let x = 0; x < 256; x += 32) g.fillRect(x, 0, 10, 256);
  g.fillStyle = 'rgba(120,160,150,0.18)';
  for (let x = 16; x < 256; x += 32) {
    for (let y = 8; y < 256; y += 32) {
      g.beginPath();
      g.arc(x + 5, y + ((x / 32) % 2) * 16, 2.2, 0, Math.PI * 2);
      g.fill();
    }
  }
  return tex(c, [8, 4]);
}

export function rugTexture(): THREE.CanvasTexture {
  const [c, g] = canvas(512, 512);
  const cx = 256;
  const rings = ['#f3dbd3', '#e9b6ae', '#f6e6dc', '#d99e9a', '#f3dbd3', '#f8ece4', '#e7b0ab', '#f3dbd3'];
  rings.forEach((col, i) => {
    g.fillStyle = col;
    g.beginPath();
    g.arc(cx, cx, 256 - i * 30, 0, Math.PI * 2);
    g.fill();
  });
  // tufted texture
  const r = rng(3);
  g.globalAlpha = 0.08;
  for (let i = 0; i < 5000; i++) {
    g.fillStyle = r() > 0.5 ? '#ffffff' : '#9a6a66';
    g.fillRect(r() * 512, r() * 512, 2, 2);
  }
  g.globalAlpha = 1;
  return tex(c);
}

/** Top face of a keyboard instrument: 3 octaves of keys. */
export function keysTexture(): THREE.CanvasTexture {
  const [c, g] = canvas(1024, 128);
  g.fillStyle = '#26272f';
  g.fillRect(0, 0, 1024, 128);
  const whites = 22;
  const kw = 1024 / whites;
  for (let i = 0; i < whites; i++) {
    g.fillStyle = '#f7f5f0';
    g.fillRect(i * kw + 1, 34, kw - 2, 94);
  }
  const pattern = [1, 1, 0, 1, 1, 1, 0];
  for (let i = 0; i < whites - 1; i++) {
    if (!pattern[i % 7]) continue;
    g.fillStyle = '#1b1c22';
    g.fillRect(i * kw + kw * 0.68, 34, kw * 0.64, 56);
  }
  // control panel strip with two knobs and a little display
  g.fillStyle = '#39c5bb';
  g.fillRect(470, 10, 84, 16);
  g.fillStyle = '#5b5e6c';
  for (const x of [80, 120, 160, 840, 880]) {
    g.beginPath();
    g.arc(x, 18, 8, 0, Math.PI * 2);
    g.fill();
  }
  return tex(c);
}

/** Simple flat-colour posters (abstract, no real artwork or logos). */
export function posterTexture(variant: number): THREE.CanvasTexture {
  const [c, g] = canvas(300, 420);
  if (variant % 2 === 0) {
    const grad = g.createLinearGradient(0, 0, 0, 420);
    grad.addColorStop(0, '#2f3b67');
    grad.addColorStop(1, '#39c5bb');
    g.fillStyle = grad;
    g.fillRect(0, 0, 300, 420);
    g.fillStyle = 'rgba(255,255,255,0.9)';
    g.beginPath();
    g.arc(150, 170, 70, 0, Math.PI * 2);
    g.fill();
    g.fillStyle = '#f09ab4';
    g.beginPath();
    g.arc(185, 150, 28, 0, Math.PI * 2);
    g.fill();
    g.strokeStyle = 'rgba(255,255,255,0.85)';
    g.lineWidth = 3;
    for (let i = 0; i < 5; i++) {
      g.beginPath();
      g.moveTo(40, 300 + i * 14);
      g.lineTo(260, 300 + i * 14);
      g.stroke();
    }
    // note heads on the staff
    g.fillStyle = '#ffffff';
    [[80, 328], [130, 314], [180, 342], [225, 300]].forEach(([x, y]) => {
      g.beginPath();
      g.ellipse(x, y, 9, 7, -0.4, 0, Math.PI * 2);
      g.fill();
      g.fillRect(x + 7, y - 40, 3, 40);
    });
  } else {
    g.fillStyle = '#fbe9d7';
    g.fillRect(0, 0, 300, 420);
    const cols = ['#f2c94c', '#f09ab4', '#39c5bb', '#7d90b0'];
    for (let i = 0; i < 4; i++) {
      g.fillStyle = cols[i];
      g.beginPath();
      g.arc(70 + (i % 2) * 160, 110 + Math.floor(i / 2) * 160, 58, 0, Math.PI * 2);
      g.fill();
    }
    g.fillStyle = '#3e4a61';
    g.fillRect(40, 360, 220, 6);
    g.fillRect(40, 376, 140, 6);
  }
  // white border
  g.strokeStyle = '#ffffff';
  g.lineWidth = 14;
  g.strokeRect(0, 0, 300, 420);
  return tex(c);
}

/** Wall clock face; call `draw(date)` to move the hands. */
export function clockTexture(): { texture: THREE.CanvasTexture; draw(d: Date): void } {
  const [c, g] = canvas(256, 256);
  const texture = tex(c);
  const draw = (d: Date) => {
    g.clearRect(0, 0, 256, 256);
    g.fillStyle = '#fffdf9';
    g.beginPath();
    g.arc(128, 128, 124, 0, Math.PI * 2);
    g.fill();
    g.lineWidth = 10;
    g.strokeStyle = '#39c5bb';
    g.stroke();
    g.fillStyle = '#3e4a61';
    for (let i = 0; i < 12; i++) {
      const a = (i / 12) * Math.PI * 2;
      const r = i % 3 === 0 ? 7 : 4;
      g.beginPath();
      g.arc(128 + Math.sin(a) * 96, 128 - Math.cos(a) * 96, r, 0, Math.PI * 2);
      g.fill();
    }
    const h = d.getHours() % 12;
    const m = d.getMinutes();
    const hand = (a: number, len: number, w: number, col: string) => {
      g.strokeStyle = col;
      g.lineWidth = w;
      g.lineCap = 'round';
      g.beginPath();
      g.moveTo(128, 128);
      g.lineTo(128 + Math.sin(a) * len, 128 - Math.cos(a) * len);
      g.stroke();
    };
    hand(((h + m / 60) / 12) * Math.PI * 2, 56, 10, '#3e4a61');
    hand((m / 60) * Math.PI * 2, 84, 6, '#3e4a61');
    g.fillStyle = '#f09ab4';
    g.beginPath();
    g.arc(128, 128, 9, 0, Math.PI * 2);
    g.fill();
    texture.needsUpdate = true;
  };
  draw(new Date());
  return { texture, draw };
}

/** Radial glow sprite (for lamp halos and fairy lights). */
export function glowTexture(): THREE.CanvasTexture {
  const [c, g] = canvas(64, 64);
  const grad = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  grad.addColorStop(0, 'rgba(255,240,210,1)');
  grad.addColorStop(0.25, 'rgba(255,214,150,0.55)');
  grad.addColorStop(1, 'rgba(255,190,120,0)');
  g.fillStyle = grad;
  g.fillRect(0, 0, 64, 64);
  return tex(c);
}

/** Album cover / book cover style small art. */
export function vinylTexture(color: string): THREE.CanvasTexture {
  const [c, g] = canvas(128, 128);
  g.fillStyle = color;
  g.fillRect(0, 0, 128, 128);
  g.fillStyle = '#1e1f26';
  g.beginPath();
  g.arc(84, 64, 46, 0, Math.PI * 2);
  g.fill();
  g.fillStyle = '#fbe9d7';
  g.beginPath();
  g.arc(84, 64, 12, 0, Math.PI * 2);
  g.fill();
  return tex(c);
}
