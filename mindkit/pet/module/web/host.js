// What the page does to the "window" it is in: in a browser, the frame is an element of the page.
//
//   host.place(width, height)          the frame has been sized for a skin (nothing to do in a browser)
//   host.dragStart/dragMove/dragEnd    the owner drags the pet: move the frame within the page
//   host.focus()                       take the keyboard, so the owner can type (the page has it already)
//   host.setTitle(text)                the Mindform's name and state, as the page's title
//
// Nothing here may break the pet.

export function createHost(frame) {
  let drag = null;
  let offset = [0, 0];
  return {
    async place() {},
    dragStart(event) {
      drag = { x: event.clientX - offset[0], y: event.clientY - offset[1] };
    },
    dragMove(event) {
      if (!drag) return;
      offset = [event.clientX - drag.x, event.clientY - drag.y];
      frame.style.translate = `${offset[0]}px ${offset[1]}px`;
    },
    dragEnd() {
      drag = null;
    },
    focus() {},
    setTitle(text) {
      document.title = text;
    },
  };
}
