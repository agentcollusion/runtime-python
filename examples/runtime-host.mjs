// Local synthetic example only. Send the temporary owner config through a pipe.
import path from 'node:path';
import { createRuntime } from '@agentcollusion/runtime/server';

if (!process.argv[2] || process.stdin.isTTY || process.stdout.isTTY)
  throw new Error('Run examples/handoff.py; the host requires private pipes.');
const host = await createRuntime({ directory: path.resolve(process.argv[2]), port: 0 });
let closing;
const close = () => closing ??= (async () => {
  await host.close();
  process.stdin.destroy();
})();
process.stdin.once('end', () => { void close(); });
process.once('SIGTERM', () => { void close(); });
process.stdin.resume();
process.stdout.write(JSON.stringify({ config: {
  url: host.url, ca: host.certificate, token: host.store.identity.token,
}, runtimeId: host.store.identity.runtimeId, fingerprint: host.store.keyFingerprint }) + '\n');
