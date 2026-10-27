// Inline the built CSS and JS of dist/modules.html into the page itself, so the module tool is one file
// with no external requests (docs/design/M11.md §1.5): the house serves it at /modules and it can be
// published as an Artifact as is. Used as a Vite plugin (vite.config.ts, vite.modules.config.ts) and runnable
// by hand:  node scripts/inline-modules.ts [dist dir]
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Plugin } from 'vite';

const PAGE = 'modules.html';

/** Inline every same-build <script type="module" src> and <link rel="stylesheet"> of the page; returns its size. */
export function inlineModulesPage(distDir: string): number {
  const page = path.join(distDir, PAGE);
  if (!existsSync(page)) throw new Error(`${page} is missing: build the modules entry first`);
  let html = readFileSync(page, 'utf-8');
  const read = (href: string): string => readFileSync(path.join(distDir, href.replace(/^\.\//, '')), 'utf-8');
  html = html.replace(/<link\b[^>]*rel="(?:modulepreload|stylesheet)"[^>]*>/g, (tag) => {
    const href = /href="([^"]+)"/.exec(tag)?.[1];
    if (!href) return tag;
    if (tag.includes('stylesheet')) return `<style>\n${read(href)}\n</style>`;
    return ''; // a modulepreload hint of a chunk that is inlined below
  });
  html = html.replace(/<script\b[^>]*type="module"[^>]*src="([^"]+)"[^>]*><\/script>/g, (_tag, src: string) => {
    let js = read(src);
    // a multi-entry build shares Vite's modulepreload polyfill as a chunk the entry imports for its side effect;
    // such an import-free sibling is spliced in; anything else means the entry is not a single file
    js = js.replace(/^import\s*["']\.\/([^"']+)["'];?\s*/gm, (_m, sibling: string) => {
      const chunk = read(`assets/${sibling}`.replace(/^assets\/assets\//, 'assets/'));
      if (/\bimport\s*\(?\s*["'`]\.{0,2}\//.test(chunk) || /\bfrom\s*["']\.{0,2}\//.test(chunk)) throw new Error(`${sibling} imports further chunks`);
      return `${chunk}\n`;
    });
    if (/\bimport\s*\(?\s*["'`]\.{0,2}\//.test(js) || /\bfrom\s*["']\.{0,2}\//.test(js)) {
      throw new Error(`${src} imports another chunk: the modules entry must bundle to a single file`);
    }
    return `<script type="module">\n${js.replace(/<\/script/gi, '<\\/script')}\n</script>`;
  });
  if (/<(script|link)\b[^>]*\b(src|href)="/.test(html)) throw new Error('dist/modules.html still references an external file');
  writeFileSync(page, html);
  return html.length;
}

/** The Vite plugin: inline after the bundle is written (only when the modules entry is part of the build). */
export function inlineModulesPlugin(): Plugin {
  let outDir = 'dist';
  return {
    name: 'mindform-inline-modules',
    apply: 'build',
    configResolved(config) {
      outDir = path.resolve(config.root, config.build.outDir);
    },
    closeBundle() {
      if (!existsSync(path.join(outDir, PAGE))) return;
      const size = inlineModulesPage(outDir);
      console.log(`  inlined ${PAGE}: ${(size / 1024).toFixed(1)} kB, no external requests`);
    },
  };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const dist = path.resolve(process.argv[2] ?? path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'dist'));
  console.log(`inlined ${PAGE}: ${inlineModulesPage(dist)} bytes`);
}
