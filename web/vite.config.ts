import { createReadStream, readdirSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { defineConfig, type Connect, type Plugin } from 'vite';
import { inlineModulesPlugin } from './scripts/inline-modules.ts';

const webDir = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(webDir, '..');
const modelsDir = path.join(repoRoot, 'assets', 'models');

// The house's Gateway (or scripts/world_mock.py) listens here in dev; `npm run dev`
// proxies same-origin /ws, /voice, /audio and the plots' asset packages to it so the client
// code never needs to know. Asset packages live under /assets/<i,j>/ (a comma: never a bundle file).
const worldServer = process.env.MINDFORM_WORLD ?? 'http://127.0.0.1:8770';
const worldProxy = {
  '/ws': { target: worldServer, ws: true },
  '/voice': { target: worldServer },
  '/audio': { target: worldServer },
  '^/assets/-?\\d+,-?\\d+/': { target: worldServer },
  '/world/plot': { target: worldServer },
};

/** Serve /models/* from assets/models (gitignored; real VRMs are placed by hand). */
function serveModels(): Plugin {
  const handler: Connect.NextHandleFunction = (req, res, next) => {
    let name: string;
    try {
      const url = new URL(req.url ?? '/', 'http://x');
      name = decodeURIComponent(url.pathname.replace(/^\/models\//, ''));
    } catch {
      res.statusCode = 400; // malformed escape such as /models/%E0%A4
      res.end();
      return;
    }
    if (name === 'index.json') {
      // which model files exist, so the client can fall back without 404 noise
      let models: string[] = [];
      try {
        models = readdirSync(modelsDir).filter((f) => f.endsWith('.vrm')).sort();
      } catch {
        /* no assets/models yet */
      }
      res.setHeader('Content-Type', 'application/json');
      res.setHeader('Cache-Control', 'no-cache');
      res.end(JSON.stringify({ models }));
      return;
    }
    if (!/^[\w.-]+\.vrm$/.test(name)) {
      res.statusCode = 404;
      res.end();
      return;
    }
    const file = path.join(modelsDir, name);
    try {
      const st = statSync(file);
      res.setHeader('Content-Type', 'model/gltf-binary');
      res.setHeader('Content-Length', String(st.size));
      res.setHeader('Cache-Control', 'no-cache');
      if (req.method === 'HEAD') {
        res.end();
        return;
      }
      createReadStream(file).pipe(res);
    } catch {
      res.statusCode = 404;
      res.end();
    }
    void next;
  };
  return {
    name: 'mindform-models',
    configureServer(server) {
      server.middlewares.use('/models', (req, res, next) => {
        req.url = '/models' + (req.url ?? '');
        handler(req, res, next);
      });
    },
    configurePreviewServer(server) {
      server.middlewares.use('/models', (req, res, next) => {
        req.url = '/models' + (req.url ?? '');
        handler(req, res, next);
      });
    },
  };
}

export default defineConfig({
  base: './',
  plugins: [serveModels(), inlineModulesPlugin()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    fs: { allow: [repoRoot] },
    proxy: worldProxy,
  },
  preview: {
    host: '127.0.0.1',
    port: 4173,
    proxy: worldProxy,
  },
  build: {
    target: 'es2022',
    chunkSizeWarningLimit: 1500,
    rolldownOptions: {
      // the room viewer, a single-character transparent preview for the desktop pet, and the module tool
      // (inlined into one file after the build by scripts/inline-modules.mjs)
      input: { main: path.join(webDir, 'index.html'), pet: path.join(webDir, 'pet.html'), modules: path.join(webDir, 'modules.html') },
    },
  },
});
