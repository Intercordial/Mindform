import type { Area } from '../protocol';

/** Chinese names for the areas of the plots this house ships (the plots' labels are in English, for the minds). */
const AREA_NAMES = new Map([
  ['studio', '工作室'],
  ['garden', '庭院'],
  ['grounds', '屋外'],
  ['meadow', '草地'],
]);
const areaName = (id: string, label?: string) => AREA_NAMES.get(id) ?? label ?? id;

export interface MemberStyle {
  name: string;
  color: string;
}

/**
 * A small segmented control at the top of the page: which area of the focus
 * plot the camera shows (from the plot's areas), and the map of the plots
 * around. Each area button carries coloured dots for the characters there.
 */
export class AreaSwitch {
  readonly el: HTMLElement;
  private readonly buttons = new Map<string, HTMLButtonElement>();
  private current = '';
  private mapId = '';

  constructor(
    root: HTMLElement,
    private readonly onPick: (id: string) => void,
    private readonly styleOf: (id: string) => MemberStyle,
  ) {
    this.el = document.createElement('nav');
    this.el.className = 'area-switch';
    this.el.setAttribute('aria-label', '视角');
    root.appendChild(this.el);
    document.addEventListener('keydown', (e) => {
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
      if (e.altKey || e.ctrlKey || e.metaKey) return;
      if ((e.key === 'm' || e.key === 'M') && this.mapId) return this.onPick(this.mapId);
      const ids = [...this.buttons.keys()].filter((id) => id !== this.mapId);
      const i = Number(e.key) - 1;
      if (Number.isInteger(i) && i >= 0 && i < ids.length) this.onPick(ids[i]);
    });
  }

  /** The focus plot's areas that have a viewpoint, then the map (`mapId`, if any). */
  setAreas(areas: Area[], mapId = ''): void {
    this.el.replaceChildren();
    this.buttons.clear();
    this.mapId = mapId;
    const all = mapId ? [...areas, { id: mapId, label: '地图' }] : areas;
    this.el.hidden = all.length < 2;
    all.forEach((a, i) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'area-btn';
      if (a.id === mapId) b.classList.add('area-map');
      b.dataset.area = a.id;
      const name = a.id === mapId ? '地图' : areaName(a.id, a.label);
      b.title = `${name}（按 ${a.id === mapId ? 'M' : i + 1}）`;
      const label = document.createElement('span');
      label.className = 'area-name';
      label.textContent = name;
      const dots = document.createElement('span');
      dots.className = 'area-dots';
      dots.setAttribute('aria-hidden', 'true');
      b.append(label, dots);
      b.addEventListener('click', () => this.onPick(a.id));
      this.el.appendChild(b);
      this.buttons.set(a.id, b);
    });
    this.setCurrent(this.current);
  }

  setCurrent(id: string): void {
    this.current = id;
    for (const [aid, b] of this.buttons) b.setAttribute('aria-pressed', String(aid === id));
  }

  /** Who is where: presence ids per area. */
  setMembers(members: Record<string, string[]>): void {
    for (const [aid, b] of this.buttons) {
      if (aid === this.mapId) continue;
      const dots = b.querySelector('.area-dots') as HTMLElement;
      const ids = Object.hasOwn(members, aid) ? members[aid] : [];
      const styles = ids.map((id) => this.styleOf(id));
      dots.replaceChildren(
        ...styles.map((s) => {
          const d = document.createElement('i');
          d.style.background = s.color;
          d.title = s.name;
          return d;
        }),
      );
      const names = styles.map((s) => s.name).join('、');
      const label = (b.querySelector('.area-name') as HTMLElement).textContent ?? aid;
      b.setAttribute('aria-label', `${label}${names ? `：${names}` : ''}`);
    }
  }
}
