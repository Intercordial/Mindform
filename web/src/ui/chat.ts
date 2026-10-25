import type { TranscriptEntry } from '../world/world-view';

const MAX_LINES = 200;

/** Lower-left notebook: transcript of the room plus the line you write on. */
export class Chat {
  private readonly list: HTMLOListElement;
  private readonly empty: HTMLElement;
  private readonly form: HTMLFormElement;
  private readonly input: HTMLInputElement;
  private readonly send: HTMLButtonElement;
  private readonly hint: HTMLElement;
  private connected = false;

  constructor(root: HTMLElement, private readonly onSay: (text: string) => boolean) {
    root.insertAdjacentHTML(
      'beforeend',
      `<section class="chat" aria-label="房间对话">
        <div class="transcript" tabindex="0" aria-label="对话记录">
          <p class="transcript-empty">在下面写一句话，房间里的三个人都会听到。</p>
          <ol class="transcript-list" aria-live="polite"></ol>
        </div>
        <form class="composer" autocomplete="off">
          <label class="visually-hidden" for="say-input">对房间里的人说</label>
          <input id="say-input" class="composer-input" name="text" maxlength="500" placeholder="对她们说点什么…" enterkeyhint="send" />
          <button class="composer-send" type="submit">说</button>
        </form>
        <p class="composer-hint" hidden></p>
      </section>`,
    );
    this.list = root.querySelector('.transcript-list')!;
    this.empty = root.querySelector('.transcript-empty')!;
    this.form = root.querySelector('.composer')!;
    this.input = root.querySelector('.composer-input')!;
    this.send = root.querySelector('.composer-send')!;
    this.hint = root.querySelector('.composer-hint')!;
    this.form.addEventListener('submit', (e) => {
      e.preventDefault();
      const text = this.input.value.trim();
      if (!text) return;
      if (!this.connected || !this.onSay(text)) {
        this.showHint('还没连上房间，这句话没有发出去。连上后再试一次。');
        return;
      }
      this.input.value = '';
      this.hint.hidden = true;
    });
    this.setConnected(false);
  }

  setConnected(connected: boolean): void {
    this.connected = connected;
    this.send.disabled = !connected;
    this.input.placeholder = connected ? '对她们说点什么…' : '连上房间后就能说话';
    if (connected) this.hint.hidden = true;
  }

  private showHint(text: string): void {
    this.hint.textContent = text;
    this.hint.hidden = false;
  }

  add(e: TranscriptEntry): void {
    this.empty.hidden = true;
    const li = document.createElement('li');
    li.className = `line line-${e.kind}`;
    if (e.color) li.style.setProperty('--accent', e.color);
    const who = document.createElement('span');
    who.className = 'line-who';
    who.textContent = e.name;
    const text = document.createElement('span');
    text.className = 'line-text';
    text.textContent = e.text;
    li.append(who, text);
    const box = this.list.parentElement!;
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    this.list.appendChild(li);
    while (this.list.children.length > MAX_LINES) this.list.firstElementChild?.remove();
    if (atBottom) box.scrollTop = box.scrollHeight;
  }
}
