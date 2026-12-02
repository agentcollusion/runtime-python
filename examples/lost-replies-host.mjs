// Fault injection only: accept a real request, then discard its committed reply.
import { once } from 'node:events';
import { appendFileSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { createServer, request as httpsRequest } from 'node:https';
import path from 'node:path';
import { createRuntime } from '@agentcollusion/runtime/server';

if (!process.argv[2] || process.stdin.isTTY || process.stdout.isTTY)
  throw new Error('Run examples/lost-replies.py with private pipes.');
const root = path.resolve(process.argv[2]);
const host = await createRuntime({ directory: path.join(root, 'runtime'), port: 0 });
const tls = JSON.parse(await readFile(path.join(root, 'runtime/tls.json'), 'utf8'));
const servers = [];
async function lossProxy(phase, expectedStatus, acceptsPath) {
  let lost = false;
  const server = createServer(tls, (request, response) => {
    // The fixed backend and exact relative paths cannot become a general proxy.
    if (request.method !== 'POST' || !acceptsPath(request.url)) {
      request.resume();
      response.writeHead(404, { 'content-type': 'application/json' }).end('{}');
      return;
    }
    const headers = { 'content-type': 'application/json' };
    for (const name of ['authorization', 'idempotency-key', 'x-claim-token'])
      if (typeof request.headers[name] === 'string') headers[name] = request.headers[name];
    const forwarded = httpsRequest(new URL(request.url, host.url), {
      method: 'POST', headers, ca: host.certificate, timeout: 5000,
    }, reply => {
      if (!lost && reply.statusCode === expectedStatus) {
        lost = true;
        reply.resume();
        reply.once('end', () => {
          try {
            appendFileSync(path.join(root, 'lost-replies.jsonl'), JSON.stringify({ phase, status: reply.statusCode }) + '\n', { mode: 0o600 });
          } finally {
            response.destroy();
          }
        });
      } else {
        response.writeHead(reply.statusCode, { 'content-type': 'application/json' });
        reply.pipe(response);
      }
    });
    forwarded.once('timeout', () => forwarded.destroy());
    forwarded.once('error', () => response.destroy());
    request.once('aborted', () => forwarded.destroy());
    request.pipe(forwarded);
  });
  servers.push(server);
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  return `https://127.0.0.1:${server.address().port}`;
}
const submission = await lossProxy('submission', 201, value => value === '/v1/tasks');
const claim = await lossProxy('claim', 200, value => /^\/v1\/tasks\/[A-Za-z0-9][A-Za-z0-9._-]{0,127}\/claim$/.test(value));
let closing;
const close = () => closing ??= (async () => {
  for (const server of servers) server.closeAllConnections();
  await Promise.all(servers.map(server => new Promise(resolve => server.close(resolve))));
  await host.close();
  process.stdin.destroy();
})();
process.stdin.once('end', () => { void close(); });
process.once('SIGTERM', () => { void close(); });
process.stdin.resume();
process.stdout.write(JSON.stringify({ config: {
  url: host.url, ca: host.certificate, token: host.store.identity.token,
}, runtimeId: host.store.identity.runtimeId, fingerprint: host.store.keyFingerprint,
  origins: { submission, claim } }) + '\n');
