"""Recover a synthetic external effect without dispatching the tool twice."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from queue import Queue
import ssl
import subprocess
from threading import Thread
from uuid import uuid4

from agentcollusion_runtime import ClientError, RuntimeClient, utc_timestamp
from handoff import HIDDEN, ROOT, cleanup, start_process, stop_process, verify, write_json


def start_host(private: Path, label: str):
    host = start_process(['node', str(Path(__file__).with_name('recovery-host.mjs')), str(private)],
                         private, label, stdout=subprocess.PIPE)
    try:
        ready = Queue()
        Thread(target=lambda: ready.put(host.stdout.readline(1024 * 1024 + 1)), daemon=True).start()
        line = ready.get(timeout=30)
        if not line or len(line) > 1024 * 1024:
            raise RuntimeError('The recovery fixture did not start with a bounded reply.')
        return host, json.loads(line)
    except BaseException:
        cleanup(host, [])
        raise


def read_external_evidence(private: Path, task_id: str, invocation_id: str, expected_input: dict):
    # This local fixture models reading an independent system of record. A real
    # adapter must authenticate that system and retain its actual observation.
    with (private / 'external-effect.json').open('rb') as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise RuntimeError('The external fixture evidence exceeds its bound.')
    observed = json.loads(raw.decode('utf-8'))
    expected = {'kind': 'synthetic-inventory-reservation', 'taskId': task_id,
                'invocationId': invocation_id, 'input': expected_input}
    if json.dumps(observed, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise RuntimeError('The external record does not match this exact task, invocation and request.')
    with (private / 'dispatches.jsonl').open('rb') as stream:
        dispatch_bytes = stream.read(1024 * 1024 + 1)
    if len(dispatch_bytes) > 1024 * 1024:
        raise RuntimeError('The external fixture dispatch log exceeds its bound.')
    rows = dispatch_bytes.decode('utf-8').splitlines()
    if len(rows) != 1 or json.loads(rows[0]) != {'invocationId': invocation_id, 'taskId': task_id}:
        raise RuntimeError('The external fixture recorded more than one dispatch or a different invocation.')
    return raw


def require_denied(action, code):
    try:
        action()
    except ClientError as error:
        if error.code == code:
            return
        raise RuntimeError('The fixture was refused for an unexpected reason.') from None
    raise RuntimeError('The expected authority or replay boundary was not enforced.')


def run_example(out: Path):
    out.mkdir(mode=0o700)
    private = out / 'private'
    private.mkdir(mode=0o700)
    (out / '.gitignore').write_text('private/\n', encoding='utf-8')
    host = None
    stopped_hosts = []
    report = None
    try:
        host, started = start_host(private, 'before-restart')
        owner = RuntimeClient.from_config(started['config'], timeout_seconds=5)
        identity = owner.create_agent({'id': 'python-recovery-worker'})
        worker = RuntimeClient.from_config({**started['config'], 'token': identity['token']}, timeout_seconds=5)
        value = {'operationId': str(uuid4()), 'itemId': 'fixture-part', 'quantity': 1}
        request = {'to': identity['id'], 'title': 'Reserve one synthetic fixture item', 'input': value,
                   'expiresAt': utc_timestamp(datetime.now(timezone.utc) + timedelta(minutes=5)),
                   'permissions': [{'operation': 'tool.invoke', 'resource': 'reserve-fixture-item'}]}
        key = str(uuid4())
        write_json(out / 'submission.json', {'key': key, 'task': request})
        task = owner.submit(request, key)['task']
        claim = worker.claim(task['id'])
        call = worker.invoke_tool(task['id'], 'reserve-fixture-item', value, claim['claimToken'])
        if call['state'] != 'uncertain' or call.get('reason') != 'handler_error':
            raise RuntimeError('The fixture did not reproduce an uncertain handler outcome.')
        write_json(out / 'uncertain-invocation.json', call)
        write_json(out / 'audit-before-restart.json', owner.audit())
        verify('verify', out / 'audit-before-restart.json', '--fingerprint', started['fingerprint'])
        checkpointed = subprocess.run(['node', str(ROOT / 'node_modules/@agentcollusion/runtime/bin/agentcollusion.mjs'),
            'checkpoint', str(out / 'audit-before-restart.json'), '--out', str(out / 'retained-head.json'),
            '--fingerprint', started['fingerprint']], cwd=ROOT, capture_output=True, timeout=20, creationflags=HIDDEN)
        if checkpointed.returncode != 0 or not (out / 'retained-head.json').is_file():
            raise RuntimeError('The Runtime evidence CLI did not retain the verified audit head.')
        # An orderly restart tests persistence after the uncertain outcome. This
        # does not simulate power loss, a corrupt disk or an OS process crash.
        if not stop_process(host):
            raise RuntimeError('The first owned host did not stop normally.')
        stopped_hosts.append(host.pid)
        host.stdout.close()
        host = None
        host, recovered = start_host(private, 'after-restart')
        if (recovered['runtimeId'] != started['runtimeId'] or recovered['fingerprint'] != started['fingerprint'] or
                recovered['config']['ca'] != started['config']['ca']):
            raise RuntimeError('The restarted host did not preserve the pinned Runtime identity.')
        owner = RuntimeClient.from_config(recovered['config'], timeout_seconds=5)
        worker = RuntimeClient.from_config({**recovered['config'], 'token': identity['token']}, timeout_seconds=5)
        current = owner.inspect_tool(call['id'])
        if current['state'] != 'uncertain' or current['taskId'] != task['id']:
            raise RuntimeError('The uncertain invocation was not preserved across the restart.')
        evidence = read_external_evidence(private, task['id'], call['id'], value)
        with (out / 'external-evidence.json').open('xb') as stream:
            stream.write(evidence)
        observation = {'disposition': 'effect_observed', 'evidenceSha256': sha256(evidence).hexdigest()}
        require_denied(lambda: worker.reconcile_tool(call['id'], observation), 'OWNER_REQUIRED')
        recorded = owner.reconcile_tool(call['id'], observation)
        if (recorded['reconciliation']['evidenceSha256'] != observation['evidenceSha256'] or
                recorded['reconciliation']['disposition'] != observation['disposition']):
            raise RuntimeError('The owner observation differs from the retained evidence.')
        write_json(out / 'owner-observation.json', recorded)
        if owner.reconcile_tool(call['id'], observation).get('replayed') is not True:
            raise RuntimeError('The identical owner observation was not replayed.')
        require_denied(lambda: owner.reconcile_tool(call['id'], {
            **observation, 'disposition': 'effect_not_observed'}), 'RECONCILIATION_CONFLICT')
        # This deliberate fixture replay checks deduplication; it is not an
        # automatic recovery loop. Observation leaves the original uncertainty.
        replay = worker.invoke_tool(task['id'], 'reserve-fixture-item', value, claim['claimToken'])
        if replay['id'] != call['id'] or replay['state'] != 'uncertain' or replay.get('replayed') is not True:
            raise RuntimeError('The replay did not preserve the original uncertain invocation.')
        if read_external_evidence(private, task['id'], call['id'], value) != evidence:
            raise RuntimeError('The external effect changed during reconciliation or replay.')
        require_denied(lambda: worker.invoke_tool(task['id'], 'reserve-fixture-item',
            {**value, 'quantity': 2}, claim['claimToken']), 'TOOL_INPUT_CONFLICT')
        if read_external_evidence(private, task['id'], call['id'], value) != evidence:
            raise RuntimeError('An additional attempt changed the observed external effect.')
        worker.complete(task['id'], {'ownerObservedFixtureEffect': True, 'invocationId': call['id'],
            'evidenceSha256': observation['evidenceSha256']}, claim['claimToken'])
        owner.revoke_agent(identity['id'])
        audit = out / 'audit.json'
        receipt = out / 'receipt.json'
        exported = owner.audit()
        write_json(audit, exported)
        write_json(receipt, owner.receipt(task['id']))
        verify('verify', audit, '--fingerprint', started['fingerprint'], '--checkpoint', out / 'retained-head.json')
        verify('verify', receipt, '--audit', audit, '--fingerprint', started['fingerprint'],
               '--checkpoint', out / 'retained-head.json')
        events = [event for event in exported['payload']['events'] if event['type'] == 'tool.reconciled']
        if (len(events) != 1 or events[0]['actor'] != 'owner' or events[0]['taskId'] != task['id'] or
                events[0]['detail']['invocationId'] != call['id'] or
                events[0]['detail']['disposition'] != observation['disposition'] or
                events[0]['detail']['evidenceSha256'] != observation['evidenceSha256']):
            raise RuntimeError('The verified audit does not contain the exact owner observation once.')
        intents = [event for event in exported['payload']['events'] if event['type'] == 'tool.started']
        if (len(intents) != 1 or intents[0]['taskId'] != task['id'] or intents[0]['actor'] != identity['id'] or
                intents[0]['detail']['invocationId'] != call['id'] or
                intents[0]['detail']['inputSha256'] != call['inputSha256']):
            raise RuntimeError('The verified audit does not bind this single tool dispatch to its request.')
        write_json(out / 'pins.json', {'runtimeId': started['runtimeId'], 'signingFingerprint': started['fingerprint'],
            'tlsCertificateSha256': sha256(ssl.PEM_cert_to_DER_cert(started['config']['ca'])).hexdigest()})
        report = {'format': 'agentcollusion-python-effect-recovery/v1', 'kind': 'synthetic-local-fixture',
                  'sameOperator': True, 'modelInference': False, 'hostRestart': 'orderly',
                  'invocationId': call['id'], 'taskId': task['id'], 'dispatchCount': 1,
                  'originalState': call['state'], 'replayedState': replay['state'],
                  'evidenceSha256': observation['evidenceSha256'], 'verifiedOwnerObservationCount': 1}
    finally:
        clean = cleanup(host, [])
        if host is not None and clean:
            stopped_hosts.append(host.pid)
    if not clean:
        raise RuntimeError('An owned host did not stop normally; no success report was written.')
    report['ownedProcessesStopped'] = True
    report['stoppedHostPids'] = stopped_hosts
    write_json(out / 'report.json', report)
    print(json.dumps({'valid': True, 'report': str(out / 'report.json'), 'modelInference': False}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', default='work/python-effect-recovery', help='A new directory under an existing parent.')
    run_example(Path(parser.parse_args().out).resolve())
