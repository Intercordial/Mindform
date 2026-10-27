// Tests of scripts/build-artifact.ts: the fragment the artifact host gets, with the report embedded as JSON
// that can neither close its own <script> nor open a tag (review C1: every `<` is escaped).  cd web && npm test
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { buildArtifact } from '../scripts/build-artifact.ts';

const PAGE =
  '<!doctype html><html><head><meta charset="utf-8"><title>x</title><style>body{color:red}</style></head>' +
  '<body><main id="app">hello</main><script type="module">console.log("app")</script></body></html>';

test('the embedded report escapes every < and parses back to the same data', () => {
  const dist = mkdtempSync(path.join(tmpdir(), 'mf-artifact-'));
  writeFileSync(path.join(dist, 'modules.html'), PAGE);
  const report = {
    schema: 2,
    note: '</script><script>alert(1)</script>',
    html: '<b>bold</b> & "quotes"   and </',
    minds: { a: { error: 'x < y' } },
  };
  const reportPath = path.join(dist, 'report.json');
  writeFileSync(reportPath, JSON.stringify(report));
  const out = path.join(dist, 'out.html');
  buildArtifact(reportPath, out, dist);
  const html = readFileSync(out, 'utf-8');
  const m = /<script id="report" type="application\/json">([\s\S]*?)<\/script>/.exec(html);
  assert.ok(m, 'the report script is embedded');
  assert.ok(!m[1].includes('<'), 'no < survives in the embedded JSON');
  assert.deepEqual(JSON.parse(m[1]), report);
  assert.ok(!html.includes('<script>alert'), 'the report cannot open a tag');
  assert.equal((html.match(/<\/script>/g) ?? []).length, 2, 'the report script and the app script, nothing more');
  assert.ok(html.startsWith('<title>Mindform Modules</title>'));
  assert.ok(!/<!doctype|<html|<head|<body/i.test(html), 'no document wrapper');
  assert.ok(html.includes('<style>body{color:red}</style>') && html.includes('<main id="app">hello</main>'));
});
