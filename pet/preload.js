'use strict';
// Runs before the pet page, isolated from it (contextIsolation + sandbox). The
// page is remote content from the world server, so it gets this tiny bridge
// and nothing else: no Node, no filesystem.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('mindformPet', {
  isPet: true,
  platform: process.platform,
  /** Pop up the pet menu (always on top, open the studio, reload, quit). */
  showMenu: () => ipcRenderer.send('pet:menu'),
});
