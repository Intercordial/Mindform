import { characterStyle } from '../characters';
import type { Area } from '../protocol';

/** Chinese names for the known areas (the layout's labels are in English, for the minds). */
const AREA_NAMES = new Map([
  ['studio', '工作室'],
  ['garden', '庭院'],
]);
const areaName = (id: string, label?: string) => AREA_NAMES.get(id) ?? label ?? id;

/**
 * A small segmented control at the top of the page: which area the camera
 * shows. Each button carries coloured dots for the characters who are there.
 */
export class AreaSwitch {
  readonly el: HTMLElement;
  private readonly buttons = new Map<string, HTMLButtonElement>();
  private current = '';

  constructor(root: HTMLElement, private readonly onPick: (id: string) => void) {
    this.el = document.createElement('nav');
    this.el.className = 'area-switch';
    this.el.setAttribute('aria-label', '视角');
    root.appendChild(this.el);
    document.addEventListener('keydown', (e) => {
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
      if (e.altKey || e.ctrlKey || e.metaKey) return;
      const ids = [...this.buttons.keys()];
      const i = Number(e.key) - 1;
      if (Number.isInteger(i) && i >= 0 && i < ids.length) this.onPick(ids[i]);
    });
  }

  setAreas(areas: Area[]): void {
    this.el.replaceChildren();
    this.buttons.clear();
    this.el.hidden = areas.length < 2;
    areas.forEach((a, i) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'area-btn';
      b.dataset.area = a.id;
      b.title = `${areaName(a.id, a.label)}（按 ${i + 1}）`;
      b.innerHTML = `<span class="area-name"></span><span class="area-dots" aria-hidden="true"></span>`;
      (b.querySelector('.area-name') as HTMLElement).textContent = areaName(a.id, a.label);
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

  /** Who is where: agent ids per area. */
  setMembers(members: Record<string, string[]>): void {
    for (const [aid, b] of this.buttons) {
      const dots = b.querySelector('.area-dots') as HTMLElement;
      const ids = Object.hasOwn(members, aid) ? members[aid] : [];
      dots.replaceChildren(
        ...ids.map((id) => {
          const s = characterStyle(id);
          const d = document.createElement('i');
          d.style.background = s.color;
          d.title = s.name;
          return d;
        }),
      );
      const names = ids.map((id) => characterStyle(id).name).join('、');
      b.setAttribute('aria-label', `${areaName(aid)}${names ? `：${names}` : ''}`);
    }
  }
}
