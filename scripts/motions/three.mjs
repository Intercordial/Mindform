// three.js from web/node_modules, so the motion scripts need no install of their own.
import { existsSync } from 'node:fs';

const url = new URL('../../web/node_modules/three/build/three.module.js', import.meta.url);
if (!existsSync(url)) throw new Error('three.js not found: run `cd web && npm install` first');
const THREE = await import(url.href);
export default THREE;
