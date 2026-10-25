// Small stroke icons (24x24) for the media controls; styled by CSS (stroke: currentColor).
const svg = (body: string, cls = '') => `<svg class="mf-icon ${cls}" viewBox="0 0 24 24" aria-hidden="true">${body}</svg>`;

export const ICONS = {
  mic: svg('<rect x="9" y="3" width="6" height="11.5" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M8.5 21h7"/>'),
  handsfree: svg(
    '<rect x="9.5" y="4" width="5" height="9.5" rx="2.5"/><path d="M7 11a5 5 0 0 0 10 0M12 16v3.5M3.8 7.5c-1.1 2.8-1.1 5.6 0 8.4M20.2 7.5c1.1 2.8 1.1 5.6 0 8.4"/>',
  ),
  speaker: svg('<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z"/><path d="M15.5 9a4 4 0 0 1 0 6M18.2 6.4a7.6 7.6 0 0 1 0 11.2"/>'),
  speakerOff: svg('<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z"/><path d="M16 9.5l5 5M21 9.5l-5 5"/>', 'mf-icon-off'),
  eye: svg('<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>'),
  watch: svg(
    '<path d="M3 8V5.5A2.5 2.5 0 0 1 5.5 3H8M16 3h2.5A2.5 2.5 0 0 1 21 5.5V8M21 16v2.5a2.5 2.5 0 0 1-2.5 2.5H16M8 21H5.5A2.5 2.5 0 0 1 3 18.5V16"/><path d="M6.5 12s2-3.5 5.5-3.5 5.5 3.5 5.5 3.5-2 3.5-5.5 3.5S6.5 12 6.5 12z"/><circle cx="12" cy="12" r="1.3" class="mf-fill"/>',
  ),
  camera: svg(
    '<path d="M3.5 8.5a2 2 0 0 1 2-2h2l1.5-2h6l1.5 2h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/><circle cx="12" cy="13" r="3.5"/>',
  ),
  monitor: svg('<rect x="3" y="4.5" width="18" height="12" rx="2"/><path d="M9 20.5h6M12 16.5v4"/>'),
  more: svg('<circle cx="5.5" cy="12" r="1.5" class="mf-fill"/><circle cx="12" cy="12" r="1.5" class="mf-fill"/><circle cx="18.5" cy="12" r="1.5" class="mf-fill"/>'),
};
