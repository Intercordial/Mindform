// The Artifact build of the module tool: the single-file page (dist/modules.html, from `vite build --config
// vite.modules.config.ts` + scripts/inline-modules.ts) turned into the fragment the claude.ai artifact host
// expects — no <!doctype>/<html>/<head>/<body> (the host wraps the page), <title> first, then the inline
// <style>, the markup, and the scripts last, with a report embedded as
// <script id="report" type="application/json"> that the page uses when no ?src= is given.
//   npm run build:artifact -- <report.json> [out]      (default out: dist/modules-artifact.html)
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { inlineModulesPage } from './inline-modules.ts';

const webDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const TITLE = 'Mindform Modules';

export function buildArtifact(reportPath: string, outPath: string, distDir = path.join(webDir, 'dist')): number {
  const page = path.join(distDir, 'modules.html');
  if (!existsSync(page)) throw new Error(`${page} is missing: run \`npm run build:modules\` first`);
  let html = readFileSync(page, 'utf-8');
  if (/<(script|link)\b[^>]*\b(src|href)="/.test(html)) inlineModulesPage(distDir);
  html = readFileSync(page, 'utf-8');
  const styles = [...html.matchAll(/<style\b[^>]*>[\s\S]*?<\/style>/g)].map((m) => m[0]);
  const scripts = [...html.matchAll(/<script\b[^>]*>[\s\S]*?<\/script>/g)].map((m) => m[0]);
  const bodyMatch = /<body\b[^>]*>([\s\S]*?)<\/body>/.exec(html);
  if (!bodyMatch) throw new Error('dist/modules.html has no <body>');
  const markup = bodyMatch[1].replace(/<script\b[^>]*>[\s\S]*?<\/script>/g, '').trim();
  const report = JSON.parse(readFileSync(reportPath, 'utf-8')) as unknown; // must be JSON; re-serialized compact
  // `<` is a JSON escape for `<`: no `<` of the report can open a tag (or close this one) inside the page
  const embedded = JSON.stringify(report).replace(/</g, '\\u003c');
  const out = [
    `<title>${TITLE}</title>`,
    `<meta name="color-scheme" content="light dark">`,
    ...styles,
    markup,
    `<script id="report" type="application/json">${embedded}</script>`,
    ...scripts,
    '',
  ].join('\n');
  if (/<!doctype|<html|<head|<body/i.test(out)) throw new Error('the artifact fragment still has a document wrapper');
  writeFileSync(outPath, out);
  return out.length;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [reportArg, outArg] = process.argv.slice(2);
  if (!reportArg) {
    console.error('usage: node scripts/build-artifact.ts <report.json> [out.html]');
    process.exit(2);
  }
  const out = path.resolve(outArg ?? path.join(webDir, 'dist', 'modules-artifact.html'));
  const size = buildArtifact(path.resolve(reportArg), out);
  console.log(`${out}: ${(size / 1024).toFixed(1)} kB (report ${path.basename(reportArg)} embedded)`);
}
