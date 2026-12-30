import { mkdir, readFile, readdir, writeFile, copyFile } from 'node:fs/promises';

const root = new URL('./', import.meta.url);
let api;
try { api = new URL(process.env.REELDROP_API_URL || ''); }
catch { throw new Error('Set REELDROP_API_URL to your HTTPS backend URL.'); }
if (api.protocol !== 'https:' || api.username || api.password || api.port || !['/', '/app', '/app/'].includes(api.pathname) || api.search || api.hash) {
  throw new Error('REELDROP_API_URL must be an HTTPS origin or its /app/ route, without credentials, query or fragment.');
}
const apiBase = api.origin + (api.pathname === '/' ? '' : '/app');
const dist = new URL('dist/', root);
const assets = ['index.html', 'sunset.mp4', 'sunset.webp'];
await mkdir(dist, { recursive: true });
for (const name of await readdir(dist)) {
  if (!assets.includes(name)) throw new Error(`Unexpected file in dist: ${name}. Keep this output directory dedicated to the frontend.`);
}
const html = await readFile(new URL('index.html', root), 'utf8');
const marker = "/* REELDROP_API_BASE */ ''";
if (!html.includes(marker)) throw new Error('Frontend API configuration marker is missing.');
const output = html.replace(marker, JSON.stringify(apiBase))
  .replace('ReelDrop | Local Video Downloader', 'ReelDrop | Online Video Downloader')
  .replace('a local video downloader built for Windows.', 'a private cloud video downloader for approved sources.');
await writeFile(new URL('index.html', dist), output, 'utf8');
for (const name of assets.slice(1)) await copyFile(new URL(name, root), new URL(name, dist));
console.log(`Built ReelDrop frontend for ${apiBase}`);
