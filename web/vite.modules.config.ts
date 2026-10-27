// The module tool alone (`npm run build:modules`): one entry, one chunk, inlined into dist/modules.html by
// scripts/inline-modules.ts. The main config builds it too, next to the viewer and the pet.
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { defineConfig } from 'vite';
import { inlineModulesPlugin } from './scripts/inline-modules.ts';

const webDir = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  base: './',
  plugins: [inlineModulesPlugin()],
  build: {
    target: 'es2022',
    emptyOutDir: false,
    modulePreload: { polyfill: false },
    cssCodeSplit: false,
    rolldownOptions: { input: { modules: path.join(webDir, 'modules.html') } },
  },
});
