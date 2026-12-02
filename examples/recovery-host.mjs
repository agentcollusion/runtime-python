// Synthetic external effect: reserve a fixture item, then lose the tool result.
import { open } from 'node:fs/promises';
import path from 'node:path';
import { createRuntime } from '@agentcollusion/runtime/server';

if (!process.argv[2] || process.stdin.isTTY || process.stdout.isTTY)
  throw new Error('Run examples/recover-effect.py with private pipes.');
const root = path.resolve(process.argv[2]);

async function durableWrite(file, text, flags) {
  const handle = await open(file, flags, 0o600);
  try {
    await handle.writeFile(text, 'utf8');
    await handle.sync();
  } finally {
    await handle.close();
  }
}

const host = await createRuntime({ directory: path.join(root, 'runtime'), port: 0,
  tools: { 'reserve-fixture-item': { async run({ input, invocationId, taskId }) {
    // Count dispatch attempts separately, so a failed duplicate write could not
    // hide a second execution. No network service or real inventory is involved.
    await durableWrite(path.join(root, 'dispatches.jsonl'), JSON.stringify({ invocationId, taskId }) + '\n', 'a');
    await durableWrite(path.join(root, 'external-effect.json'), JSON.stringify({
      kind: 'synthetic-inventory-reservation', invocationId, taskId, input,
    }) + '\n', 'wx');
    throw new Error('The fixture committed its effect but lost the tool result.');
  } } },
});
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
