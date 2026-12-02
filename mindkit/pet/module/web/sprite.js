// Drawing the pet. Four layers, of which the topmost that is active is the one drawn:
//
//   the passage      arrive, leave: a state of the skin played once over everything as the Mindform comes or goes
//   the state        idle, awake, dreaming, birth, offline, and away (drawn by the face where the Mindform is not):
//                    always there; a missing state is drawn as idle
//   the expression   replaces the state for its `seconds`
//   the reaction     what the face plays by itself (petted, talk); `name@status` is preferred in that state
//
// The canvas has one backing pixel per device pixel and is drawn without smoothing, so image pixels stay square
// and sharp. Nothing runs between frames: a timer wakes the player when the picture next changes.

export class Player {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d', { willReadFrequently: true });
    this.skin = null;
    this.scale = 1;
    this.status = 'offline';
    this.stateSince = performance.now();
    this.expression = null; // {name, since, until}
    this.reaction = null; // {name, since, until}; until = Infinity: until stopped
    this.passage = null; // {name, since, until, onEnd}: arrive or leave, played once
    this.shown = null; // what is on the canvas: {layer, name, frame}
    this._timer = null;
    this._watchPixelRatio();
  }

  /** The size of the pet on screen, in CSS pixels. */
  get size() {
    return this.skin ? [this.skin.cell[0] * this.scale, this.skin.cell[1] * this.scale] : [0, 0];
  }

  setSkin(skin, scale) {
    this.skin = skin;
    this.scale = scale || skin.scale;
    this.stateSince = performance.now();
    if (this.expression && !skin.expressions[this.expression.name]) this.expression = null;
    this._resize();
  }

  setStatus(status) {
    if (status === this.status) return;
    this.status = status;
    this.stateSince = performance.now();
    this.refresh();
  }

  /** Show an expression of the skin for its seconds; `none` ends the one showing. False when there is none such. */
  express(name) {
    if (name === 'none') {
      this.expression = null;
      this.refresh();
      return true;
    }
    const anim = this.skin?.expressions[name];
    if (!anim) return false;
    const now = performance.now();
    this.expression = { name, since: now, until: now + anim.seconds * 1000 };
    this.refresh();
    return true;
  }

  /** Play a state of the skin once over everything (`arrive`, `leave`), then call onEnd. False when the skin has
   *  no such state. One that is playing is ended first (without its onEnd). */
  pass(name, onEnd = () => {}) {
    const anim = this.skin?.states[name];
    if (!anim) return false;
    const now = performance.now();
    this.passage = { name, since: now, until: now + anim.total, onEnd };
    this.refresh();
    return true;
  }

  /** The passage playing, or null. */
  get passing() {
    return this.passage?.name ?? null;
  }

  /** Play a reaction: for `seconds`, or until stopReaction when seconds is not given. */
  react(name, seconds) {
    const now = performance.now();
    const anim = this._reaction(name);
    let until = seconds === undefined ? Infinity : now + seconds * 1000;
    if (anim && !anim.loop && seconds !== undefined) until = now + anim.total;
    this.reaction = { name, since: now, until };
    this.refresh();
  }

  stopReaction(name) {
    if (this.reaction?.name !== name) return;
    this.reaction = null;
    this.refresh();
  }

  /** Whether the picture is opaque at a point of the canvas, given in CSS pixels. */
  opaqueAt(x, y) {
    const { canvas } = this;
    const px = Math.floor((x * canvas.width) / canvas.clientWidth);
    const py = Math.floor((y * canvas.height) / canvas.clientHeight);
    if (!(px >= 0 && py >= 0 && px < canvas.width && py < canvas.height)) return false;
    try {
      return this.ctx.getImageData(px, py, 1, 1).data[3] > 16;
    } catch {
      return true;
    }
  }

  // -- internals

  _reaction(name) {
    const all = this.skin?.reactions || {};
    return all[`${name}@${this.status}`] || all[name] || null;
  }

  /** The layer to draw now: {layer, name, anim, since, until}. */
  _current(now) {
    const { skin } = this;
    if (this.passage && (now >= this.passage.until || !skin.states[this.passage.name])) {
      const { onEnd } = this.passage;
      this.passage = null;
      queueMicrotask(onEnd);
    }
    if (this.passage) {
      const anim = skin.states[this.passage.name];
      return { layer: 'passage', name: this.passage.name, anim, ...this.passage };
    }
    if (this.reaction && now >= this.reaction.until) this.reaction = null;
    if (this.expression && now >= this.expression.until) this.expression = null;
    if (this.reaction) {
      const anim = this._reaction(this.reaction.name);
      if (anim) return { layer: 'reaction', name: this.reaction.name, anim, ...this.reaction };
    }
    if (this.expression) {
      const anim = skin.expressions[this.expression.name];
      if (anim) return { layer: 'expression', name: this.expression.name, anim, ...this.expression };
    }
    const name = skin.states[this.status] ? this.status : 'idle';
    return { layer: 'state', name, anim: skin.states[name], since: this.stateSince, until: Infinity };
  }

  /** Draw what is due now and sleep until the picture changes again. */
  refresh() {
    clearTimeout(this._timer);
    if (!this.skin) return;
    const now = performance.now();
    const cur = this._current(now);
    const { anim } = cur;
    const elapsed = now - cur.since;
    const loop = anim.loop && cur.layer !== 'passage'; // a passage plays once
    const at = loop ? elapsed % anim.total : Math.min(elapsed, anim.total - 0.001);
    let frame = anim.frames - 1;
    while (frame > 0 && anim.starts[frame] > at) frame -= 1;

    const { canvas } = this;
    // a reaction the skin has no picture for is left to the style sheet (a wiggle)
    const bare = this.reaction && cur.layer !== 'reaction' ? this.reaction.name : '';
    if (canvas.dataset.react !== bare) canvas.dataset.react = bare;
    canvas.classList.toggle('dim', this.status === 'offline' && !this.skin.states.offline);

    const shown = this.shown;
    if (!shown || shown.anim !== anim || shown.frame !== frame) {
      const [cw, ch] = this.skin.cell;
      this.ctx.imageSmoothingEnabled = false;
      this.ctx.clearRect(0, 0, canvas.width, canvas.height);
      this.ctx.drawImage(anim.image, frame * cw, 0, cw, ch, 0, 0, canvas.width, canvas.height);
    }
    this.shown = { layer: cur.layer, name: cur.name, anim, frame };

    // when does the picture change next: at the next frame, or when a layer ends
    let wait = Infinity;
    if (anim.frames > 1 && (loop || frame < anim.frames - 1)) wait = anim.starts[frame] + anim.durations[frame] - at;
    for (const layer of [this.passage, this.reaction, this.expression]) if (layer) wait = Math.min(wait, layer.until - now);
    if (wait !== Infinity) this._timer = setTimeout(() => this.refresh(), Math.max(4, wait));
  }

  _resize() {
    const [w, h] = this.size;
    const ratio = window.devicePixelRatio || 1;
    const { canvas } = this;
    canvas.style.width = `${w}px`;
    canvas.style.height = `${h}px`;
    canvas.width = Math.max(1, Math.round(w * ratio));
    canvas.height = Math.max(1, Math.round(h * ratio));
    this.shown = null;
    this.refresh();
  }

  /** Redraw at the new density when the window moves to a display with another one. */
  _watchPixelRatio() {
    const query = window.matchMedia(`(resolution: ${window.devicePixelRatio || 1}dppx)`);
    query.addEventListener?.(
      'change',
      () => {
        if (this.skin) this._resize();
        this._watchPixelRatio();
      },
      { once: true },
    );
  }
}
