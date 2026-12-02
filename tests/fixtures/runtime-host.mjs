import { once } from 'node:events';
import { readFile } from 'node:fs/promises';
import { createServer as httpServer } from 'node:http';
import { createServer as httpsServer, request as httpsRequest } from 'node:https';
import path from 'node:path';
import { createRuntime } from '@agentcollusion/runtime/server';

const root = process.argv[2];
if (!root) throw new Error('A private fixture directory is required.');
const counts = new Map();
function count(id) {
  counts.set(id, (counts.get(id) ?? 0) + 1);
  return counts.get(id);
}
const host = await createRuntime({ directory: path.join(root, 'runtime'), port: 0, tools: {
  check: { run: ({ invocationId }) => ({ count: count(invocationId) }) },
  uncertain: { run() { throw new Error('A synthetic effect has an unknown outcome.'); } },
  'unsafe-number': { run: () => ({ value: 2 ** 60 }) },
  slow: { timeoutMs: 15000, async run({ invocationId }) {
    const attempts = count(invocationId);
    await new Promise(resolve => setTimeout(resolve, 2000));
    return { count: attempts };
  } },
} });
const other = await createRuntime({ directory: path.join(root, 'other-runtime'), port: 0 });
const tls = JSON.parse(await readFile(path.join(root, 'runtime', 'tls.json'), 'utf8'));
const servers = [];
async function listen(server, https = true) {
  servers.push(server);
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  return `${https ? 'https' : 'http'}://127.0.0.1:${server.address().port}`;
}
let redirected = 0;
const sink = await listen(httpServer((request, response) => {
  if (request.url !== '/stats') redirected++;
  response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ redirected }));
}), false);
const origins = {};
origins['lost-submission'] = await listen(httpsServer(tls, (request, response) => {
  if (request.method !== 'POST' || request.url !== '/v1/tasks') {
    response.writeHead(404, { 'content-type': 'application/json' }).end('{}');
    return;
  }
  const forwarded = httpsRequest(new URL('/v1/tasks', host.url), {
    method: 'POST', headers: { ...request.headers, host: new URL(host.url).host }, ca: host.certificate,
  }, reply => {
    if (reply.statusCode !== 201) {
      response.writeHead(reply.statusCode, { 'content-type': 'application/json' });
      reply.pipe(response);
      return;
    }
    // Let the real host commit, then lose only the caller's response.
    reply.resume();
    reply.once('end', () => response.destroy());
  });
  forwarded.once('error', () => response.destroy());
  request.pipe(forwarded);
}));
for (const mode of ['redirect', 'invalid-json', 'invalid-utf8', 'duplicate', 'nonfinite', 'array', 'html', 'oversized', 'error']) {
  origins[mode] = await listen(httpsServer(tls, (_request, response) => {
    const json = value => response.writeHead(200, { 'content-type': 'application/json' }).end(value);
    if (mode === 'redirect') return response.writeHead(302, { Location: sink + '/v1/info' }).end();
    if (mode === 'invalid-json') return json('{');
    if (mode === 'invalid-utf8') return json(Buffer.from([255]));
    if (mode === 'duplicate') return json('{"field":1,"field":2}');
    if (mode === 'nonfinite') return json('{"field":1e400}');
    if (mode === 'array') return json('[]');
    if (mode === 'html') return response.writeHead(200, { 'content-type': 'text/html' }).end('private fixture body');
    if (mode === 'oversized') return json(JSON.stringify({ value: 'x'.repeat(4096) }));
    response.writeHead(401, { 'content-type': 'application/json' }).end(JSON.stringify({
      error: { code: 'UNAUTHENTICATED', message: 'private fixture body' },
    }));
  }));
}
// A private pipe is the only credential channel; argv contains a directory only.
process.stdout.write(JSON.stringify({ config: { url: host.url, ca: host.certificate, token: host.store.identity.token },
  fingerprint: host.store.keyFingerprint, otherCa: other.certificate, origins, sink }) + '\n');
let closing;
const close = () => closing ??= (async () => {
  for (const server of servers) server.closeAllConnections();
  await Promise.all(servers.map(server => new Promise(resolve => server.close(resolve))));
  await Promise.all([host.close(), other.close()]);
})();
process.stdin.once('data', () => { void close(); });
process.stdin.once('end', () => { void close(); });
process.once('SIGTERM', () => { void close(); });
