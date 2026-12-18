import { createHash } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';

const filename = 'agentcollusion-runtime-0.1.0-beta.8.tgz';
const expected = '645fd72d70c5decd60cf5f58b998c96cf692955f1b0c14835a57dd31081ea16f';
const size = 59593;
const release = await fetch(`https://github.com/agentcollusion/runtime/releases/download/v0.1.0-beta.8/${filename}`, {
  redirect: 'manual', signal: AbortSignal.timeout(15000),
});
if (release.status !== 302) throw new Error('Expected a GitHub release asset redirect.');
const target = new URL(release.headers.get('location'));
if (target.origin !== 'https://release-assets.githubusercontent.com' || target.username || target.password)
  throw new Error('Unexpected GitHub asset host.');
const reply = await fetch(target, { redirect: 'error', signal: AbortSignal.timeout(15000) });
if (reply.status !== 200 || !reply.body) throw new Error('Expected the public Runtime beta.8 archive.');
const chunks = [];
let bytes = 0;
for await (const chunk of reply.body) {
  bytes += chunk.byteLength;
  if (bytes > size) throw new Error('Runtime archive exceeded its pinned byte count.');
  chunks.push(chunk);
}
const archive = Buffer.concat(chunks);
if (bytes !== size || createHash('sha256').update(archive).digest('hex') !== expected)
  throw new Error('Runtime archive differs from the pinned public release.');
await mkdir(new URL('../work/', import.meta.url), { recursive: true });
await writeFile(new URL(`../work/${filename}`, import.meta.url), archive);
console.log('Verified public Runtime beta.8: 59593 bytes, pinned SHA-256.');
