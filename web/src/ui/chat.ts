import type { Caption } from '../media/media-controls';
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
  private readonly caption: HTMLElement;
  private readonly captionText: HTMLElement;
  private readonly section: HTMLElement;
  private readonly box: HTMLElement;
  private readonly toggle: HTMLButtonElement;
  /** Where a page may put the area switch on small screens (next to the transcript toggle). */
  readonly barSlot: HTMLElement;
  private connected = false;
  /** Keys of server talk lines shown so far (in order), to merge snapshot history. */
  private readonly serverKeys: string[] = [];

  constructor(root: HTMLElement, private readonly onSay: (text: string) => boolean) {
    root.insertAdjacentHTML(
      'beforeend',
      `<section class="chat" aria-label="房间对话">
        <div class="transcript" tabindex="0" aria-label="对话记录">
          <p class="transcript-empty">在下面写一句话，这块地上的她们都会听到。</p>
          <ol class="transcript-list" aria-live="polite"></ol>
        </div>
        <div class="chat-bar">
          <div class="chat-bar-slot"></div>
          <button type="button" class="chat-toggle" aria-expanded="false" title="展开对话记录">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 15l6-6 6 6"/></svg><span class="chat-toggle-label">对话</span>
          </button>
        </div>
        <form class="composer" autocomplete="off">
          <label class="visually-hidden" for="say-input">对房间里的人说</label>
          <input id="say-input" class="composer-input" name="text" maxlength="500" placeholder="对她们说点什么…" enterkeyhint="send" />
          <p class="composer-caption" data-kind="listening" aria-live="polite" hidden><span class="composer-caption-dot" aria-hidden="true"></span><span class="composer-caption-text"></span></p>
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
    this.caption = root.querySelector('.composer-caption')!;
    this.captionText = root.querySelector('.composer-caption-text')!;
    this.section = root.querySelector('.chat')!;
    this.box = root.querySelector('.transcript')!;
    this.toggle = root.querySelector('.chat-toggle')!;
    this.barSlot = root.querySelector('.chat-bar-slot')!;
    // small screens show the transcript collapsed to its last lines (CSS); the toggle opens it
    this.section.dataset.collapsed = 'true';
    this.toggle.addEventListener('click', () => this.setCollapsed(this.section.dataset.collapsed !== 'true'));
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

  /** Collapse the transcript to its last lines (small screens) or open it. */
  setCollapsed(collapsed: boolean): void {
    this.section.dataset.collapsed = String(collapsed);
    this.toggle.setAttribute('aria-expanded', String(!collapsed));
    this.toggle.title = collapsed ? '展开对话记录' : '收起对话记录';
    this.box.scrollTop = this.box.scrollHeight;
  }

  /** The composer's text box (e.g. to keep it in view above an on-screen keyboard). */
  get inputEl(): HTMLInputElement {
    return this.input;
  }

  /** A line that was accepted but not delivered after all: give it back. */
  restore(text: string): void {
    if (!this.input.value.trim()) this.input.value = text;
    this.showHint('连接断开了，这句话没有发出去，已经放回输入框。');
  }

  setConnected(connected: boolean): void {
    this.connected = connected;
    this.send.disabled = !connected;
    this.input.placeholder = connected ? '对她们说点什么…' : '连上房间后就能说话';
    if (connected) this.hint.hidden = true;
  }

  /** Put the push-to-talk button at the start of the composer. */
  mountMic(button: HTMLElement): void {
    this.form.prepend(button);
  }

  /** Put the media toolbar under the composer. */
  mountTools(el: HTMLElement): void {
    this.form.after(el);
  }

  /** Live speech caption over the input (interim text, "sent", errors); null hides it. */
  setCaption(c: Caption | null): void {
    this.caption.hidden = !c;
    if (!c) return;
    this.caption.dataset.kind = c.kind;
    // the text box is right-to-left so a long phrase shows its newest words; <bdi> keeps the text itself LTR
    const bdi = document.createElement('bdi');
    bdi.dir = 'ltr';
    bdi.textContent = c.kind === 'listening' ? '正在听…' : c.kind === 'sent' ? `已发送：${c.text}` : c.text;
    this.captionText.replaceChildren(bdi);
  }

  private showHint(text: string): void {
    this.hint.textContent = text;
    this.hint.hidden = false;
  }

  /**
   * Recent talk from a snapshot. On first load it fills the transcript; after a
   * reconnect only what was missed is appended (found by overlapping the last
   * lines already shown).
   */
  mergeHistory(entries: TranscriptEntry[]): void {
    const keys = this.serverKeys;
    let start = 0;
    if (keys.length && entries.length) {
      start = -1;
      for (let j = entries.length; j > 0 && start < 0; j--) {
        const need = Math.min(j, keys.length, 4);
        let n = 0;
        while (n < need && entries[j - 1 - n].key === keys[keys.length - 1 - n]) n++;
        if (n === need) start = j;
      }
      if (start < 0) {
        start = 0;
        this.add({ kind: 'note', who: 'system', name: '', text: '重新连上了，下面是最近的对话' });
      }
    }
    for (const e of entries.slice(start)) this.add(e);
  }

  /** How many of the house's minds are on the plot the window shows: the empty transcript says who will hear. */
  setHearers(n: number): void {
    this.empty.textContent =
      n === 0
        ? '她们都不在这块地上：在这里说的话，她们听不到。'
        : n === 1
          ? '在下面写一句话，这块地上的她会听到。'
          : '在下面写一句话，这块地上的她们都会听到。';
  }

  add(e: TranscriptEntry): void {
    this.empty.hidden = true;
    this.section.dataset.hasLines = 'true';
    const box = this.list.parentElement!;
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    const li = document.createElement('li');
    li.className = `line line-${e.kind}`;
    if (e.key) {
      this.serverKeys.push(e.key);
      if (this.serverKeys.length > MAX_LINES) this.serverKeys.shift();
    }
    if (e.ts) li.title = new Date(e.ts * 1000).toLocaleString();
    if (e.voice) li.classList.add('line-voice');
    if (e.color) li.style.setProperty('--accent', e.color);
    const text = document.createElement('span');
    text.className = 'line-text';
    text.textContent = e.text;
    if (e.kind !== 'note') {
      const who = document.createElement('span');
      who.className = 'line-who';
      who.textContent = e.name;
      li.append(who);
    }
    if (e.voice) {
      const mark = document.createElement('span');
      mark.className = 'line-voice-mark';
      mark.title = '语音';
      mark.setAttribute('aria-label', '（语音）');
      mark.innerHTML =
        '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="11.5" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/></svg>';
      li.append(mark);
    }
    li.append(text);
    if (e.image) {
      const img = document.createElement('img');
      img.className = 'line-thumb';
      img.src = e.image;
      img.alt = e.text;
      img.decoding = 'async';
      // keep following the conversation once the thumbnail has its height
      if (atBottom) img.addEventListener('load', () => (box.scrollTop = box.scrollHeight), { once: true });
      li.append(img);
    }
    this.list.appendChild(li);
    while (this.list.children.length > MAX_LINES) this.list.firstElementChild?.remove();
    if (atBottom || this.section.dataset.collapsed === 'true') box.scrollTop = box.scrollHeight;
  }
}
