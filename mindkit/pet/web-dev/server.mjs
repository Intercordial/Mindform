#!/usr/bin/env node
// Development: serves the pet's page to a browser and runs a fake pet module for it to connect to.
//
//   node server.mjs [--port 8715] [--pet-port 8716] [--key dev] [--name Aki] [--skin skin] [--host 127.0.0.1]
//
// Then open the address it prints. The fake module is told what to do by lines on standard input, or by the same
// lines sent with `curl -d 'say 你好' http://127.0.0.1:8715/control`. `help` lists them.
// To look at real art, point --skin at its folder (for example ../../../body/look).
// A page opened with &log in its address sends its warnings and errors here, and they are printed.

import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';
import { FakePet, loadSkin } from './fakepet.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = here;
const web = path.join(root, '..', 'module', 'web'); // the page: the pet module serves it too, to a phone's browser
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.png': 'image/png', '.json': 'application/json' };

/** The page's Content-Security-Policy as the pet module serves it (WEB_CSP in ../module/node.py), so that the page
 *  is held to the same rules here. */
export function appCsp() {
  const node = fs.readFileSync(path.join(root, '..', 'module', 'node.py'), 'utf8');
  return JSON.parse(node.match(/^WEB_CSP = ("[^"\n]*")/m)[1]);
}

/** Serve the page, mindkit/pet/module/web. `control(line)` handles POST /control; `log(line)` receives what a page sends with ?log. */
export function serve({ port = 0, host = '127.0.0.1', control = null, log = null } = {}) {
  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, 'http://x');
    if (url.pathname === '/log' && req.method === 'POST') {
      let body = '';
      for await (const chunk of req) body += chunk;
      log?.(body.slice(0, 4000));
      return res.writeHead(204).end();
    }
    if (url.pathname === '/control' && control) {
      let body = '';
      for await (const chunk of req) body += chunk;
      const answer = await control(body.trim() || url.searchParams.get('do') || 'help');
      res.writeHead(200, { 'content-type': 'text/plain; charset=utf-8' });
      return res.end(`${answer}\n`);
    }
    const name = url.pathname === '/' ? '/index.html' : decodeURIComponent(url.pathname);
    const file = path.join(web, path.normalize(name));
    if (!file.startsWith(web + path.sep)) return res.writeHead(403).end();
    fs.readFile(file, (error, data) => {
      if (error) return res.writeHead(404).end('not found');
      res.writeHead(200, {
        'content-type': TYPES[path.extname(file)] || 'application/octet-stream',
        'cache-control': 'no-store',
        'content-security-policy': appCsp(),
      });
      res.end(data);
    });
  });
  return new Promise((resolve) => server.listen(port, host, () => resolve(server)));
}

const HELP = `state idle|awake|dreaming|birth|offline   the Mindform's state
say TEXT                                  the Mindform says TEXT (\\n makes a new line)
long                                      it says something long
letter [TITLE]                            it leaves a letter (a long one, with headings, lists and code)
letters                                   the letters and whether each is read
express NAME|none                         an expression of the skin
go PLACE|none                             the Mindform goes to another place (open a second page with &place=phone)
places                                    the places of the faces connected, and where the Mindform is
skin FOLDER                               send another skin (skin, skin-alt, …)
drop                                      close the connections (the module restarted)
down / up                                 stop / start listening (the server went away / came back)
freeze / thaw                             stop / start answering, without closing (a connection that died silently)
log                                       what arrived on text, touch, read, call and send_off`;

const LONG = `我刚才把今天的日志整理了一遍，有三件事想跟你说。

第一，早上的备份已经完成，一共 1.2 GB，比昨天多了一点，主要是新的对话记录。
第二，你让我留意的那个仓库有了新的提交：修了连接超时的问题，我看了一下改动，觉得可以合并。
第三，下午三点有一个提醒：给妈妈打电话。

Here is some English too, to see how mixed text wraps: the quick brown fox jumps over the lazy dog, and a long URL https://example.com/a/very/long/path/that/does/not/break/naturally?with=query&and=more

就这些。要我现在处理第二件事吗？`;

export const LETTER = `今天替你看了三件事，写在这里，有空的时候看。

# 备份

早上的备份已经完成，一共 **1.2 GB**，比昨天多了一点：
- 新的对话记录
- 两张照片
- 一份 \`notes.md\`

## 那个仓库

有了新的提交，修了连接超时的问题。我看了改动：

\`\`\`
- timeout = 10
+ timeout = 30
\`\`\`

> 我觉得可以合并，等你说一声。

---

1. 下午三点：给妈妈打电话
2. 晚上：<b>不是标记</b>，只是文字

${'这一段很长，用来看看滚动。'.repeat(40)}

就这些。`;

/** Carry out one line of the control language on a FakePet. Returns what to print. */
export async function command(pet, line, { petPort, host }) {
  const [verb, ...rest] = line.trim().split(/\s+/);
  const arg = line.trim().slice(verb.length).trim();
  switch (verb) {
    case 'state': pet.setState(rest[0] || 'idle'); return `state ${rest[0] || 'idle'}`;
    case 'say': pet.say(arg.replaceAll('\\n', '\n')); return 'said';
    case 'long': pet.say(LONG); return 'said';
    case 'letter': return `letter ${pet.letter({ title: arg || '今天的三件事', body: LETTER }).id}`;
    case 'letters': return pet.letters.map((l) => `${l.id}  ${l.read ? 'read  ' : 'unread'}  ${l.title}`).join('\n') || '(no letters)';
    case 'express': pet.express(rest[0] || 'none'); return `express ${rest[0] || 'none'}`;
    case 'go': pet.go(!rest[0] || rest[0] === 'none' ? null : rest[0]); return `here: ${pet.here ?? 'nowhere'}`;
    case 'places': return `${pet.places.join(', ') || '(no faces)'}; here: ${pet.here ?? 'nowhere'}`;
    case 'skin': pet.setSkin(loadSkin(path.resolve(root, arg))); return `skin ${arg}`;
    case 'drop': pet.drop(); return 'dropped';
    case 'down': await pet.close(); return 'not listening';
    case 'up': if (!pet.server) await pet.listen(petPort, host); return 'listening';
    case 'freeze': pet.freeze(true); return 'frozen';
    case 'thaw': pet.freeze(false); return 'thawed';
    case 'log': return pet.received.map((item) => `${item.port}: ${JSON.stringify(item.data)}`).join('\n') || '(nothing yet)';
    case '': return '';
    default: return HELP;
  }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const opt = (name, fallback) => (args.includes(`--${name}`) ? args[args.indexOf(`--${name}`) + 1] : fallback);
  const host = opt('host', '127.0.0.1');
  const port = Number(opt('port', 8715));
  const petPort = Number(opt('pet-port', 8716));
  const key = opt('key', 'dev');

  const pet = new FakePet({ key, name: opt('name', 'Aki'), skin: loadSkin(path.resolve(root, opt('skin', 'skin'))), log: (line) => console.log(`  ${line}`) });
  await pet.listen(petPort, host);
  const run = (line) => command(pet, line, { petPort, host });
  await serve({ port, host, control: run, log: (line) => console.log(`  page ${line}`) });

  const shown = host === '0.0.0.0' ? '127.0.0.1' : host;
  console.log(`fake pet module:  ws://${shown}:${petPort}/?key=${key}`);
  console.log(`the pet's page:   http://${shown}:${port}/?url=ws://${shown}:${petPort}/&key=${key}`);
  console.log(`commands (type one, or: curl -d 'say 你好' http://${shown}:${port}/control):\n${HELP}\n`);
  readline.createInterface({ input: process.stdin }).on('line', async (line) => {
    try {
      const answer = await run(line);
      if (answer) console.log(answer);
    } catch (error) {
      console.log(`error: ${error.message}`);
    }
  });
}
