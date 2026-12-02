"""Recover one accepted task after deliberately losing submission and claim replies."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import ssl
import subprocess
from uuid import uuid4

from agentcollusion_runtime import RuntimeClient, TransportError, utc_timestamp
from handoff import cleanup, read_started, retain_checkpoint, start_process, verify, wait_for, write_json


def expect_lost_reply(phase, action):
    try:
        action()
    except TransportError as error:
        if error.code == 'CONNECTION_ERROR' and error.may_have_committed:
            return {'phase': phase, 'code': error.code, 'mayHaveCommitted': True}
        raise RuntimeError('The fixture did not lose the expected committed reply.') from None
    raise RuntimeError('The fixture returned a reply instead of losing it.')


def retained_submission(file: Path, expected_sha256: str):
    with file.open('rb') as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024 or sha256(raw).hexdigest() != expected_sha256:
        raise RuntimeError('The retained submission changed; inspect it before authorizing a replay.')
    return json.loads(raw.decode('utf-8'))


def run_example(out: Path):
    out.mkdir(mode=0o700)
    private = out / 'private'
    private.mkdir(mode=0o700)
    (out / '.gitignore').write_text('private/\n', encoding='utf-8')
    host = None
    report = None
    try:
        host = start_process(['node', str(Path(__file__).with_name('lost-replies-host.mjs')), str(private)],
                             private, 'host', stdout=subprocess.PIPE)
        started = read_started(host)
        owner = RuntimeClient.from_config(started['config'], timeout_seconds=5)
        identity = owner.create_agent({'id': 'python-reply-recovery-worker'})
        worker_config = {**started['config'], 'token': identity['token']}
        worker = RuntimeClient.from_config(worker_config, timeout_seconds=5)
        write_json(out / 'initial-audit.json', owner.audit())
        retain_checkpoint(out / 'initial-audit.json', out / 'retained-head.json', started['fingerprint'])
        request = {'to': identity['id'], 'title': 'Recover one synthetic accepted request',
                   'input': {'fixture': 'lost-replies'}, 'requiredArtifacts': ['result'],
                   'expiresAt': utc_timestamp(datetime.now(timezone.utc) + timedelta(minutes=5)),
                   'permissions': [{'operation': 'artifact.write', 'resource': 'result'}]}
        record = {'format': 'agentcollusion-retained-submission/v1', 'sender': 'owner',
                  'runtimeId': started['runtimeId'], 'signingFingerprint': started['fingerprint'],
                  'key': str(uuid4()), 'task': request}
        file = out / 'submission.json'
        write_json(file, record)  # The exact request and key exist before sending.
        expected_sha256 = sha256(file.read_bytes()).hexdigest()
        write_json(out / 'submission-digest.json', {'sha256': expected_sha256})
        lossy_sender = RuntimeClient.from_config({**started['config'], 'url': started['origins']['submission']}, timeout_seconds=5)
        failures = [expect_lost_reply('submission', lambda: lossy_sender.submit(request, record['key']))]
        summaries = owner.tasks()['tasks']
        if len(summaries) != 1:
            raise RuntimeError('The authoritative host did not retain exactly one accepted task.')
        accepted = owner.task(summaries[0]['id'])
        if accepted['to'] != identity['id'] or accepted['input'] != request['input']:
            raise RuntimeError('The accepted task does not match the retained intended request.')
        # This deliberate fixture replay uses the exact retained key/request and
        # same sender at the same Runtime. It is not an automatic retry policy.
        retained = retained_submission(file, expected_sha256)
        replay = owner.submit(retained['task'], retained['key'])
        if replay.get('replayed') is not True or replay['task']['id'] != accepted['id']:
            raise RuntimeError('The retained submission replay did not return the original task.')
        write_json(out / 'accepted-task.json', replay['task'])
        lossy_worker = RuntimeClient.from_config({**worker_config, 'url': started['origins']['claim']}, timeout_seconds=5)
        failures.append(expect_lost_reply('claim', lambda: lossy_worker.claim(accepted['id'], lease_ms=2000)))
        observed = owner.task(accepted['id'])
        if observed['generation'] != 1:
            raise RuntimeError('The first committed claim was not visible to the owner.')
        # No token from the lost response is available. Wait for host-reported
        # recovery eligibility instead of immediately claiming or inventing one.
        wait_for(worker.inbox, lambda reply: any(item['id'] == accepted['id'] and item['claimable'] for item in reply['tasks']))
        claim = worker.claim(accepted['id'])
        if claim['task']['generation'] != 2:
            raise RuntimeError('The recovered claim did not advance to generation two.')
        delivery = {'fixture': 'one accepted task, two deliberately lost replies', 'claimGeneration': 2}
        worker.put_artifact(accepted['id'], 'result', delivery, claim['claimToken'])
        worker.complete(accepted['id'], {'recoveredAfterLostReplies': True}, claim['claimToken'])
        owner.revoke_agent(identity['id'])
        if len(owner.tasks()['tasks']) != 1:
            raise RuntimeError('Recovery created an additional task.')
        faults = [json.loads(line) for line in (private / 'lost-replies.jsonl').read_text(encoding='utf-8').splitlines()]
        if faults != [{'phase': 'submission', 'status': 201}, {'phase': 'claim', 'status': 200}]:
            raise RuntimeError('The fixture did not discard both successful backend replies exactly once.')
        write_json(out / 'lost-replies.json', failures)
        audit = out / 'audit.json'
        receipt = out / 'receipt.json'
        artifact = out / 'result.json'
        exported = owner.audit()
        write_json(audit, exported)
        write_json(receipt, owner.receipt(accepted['id']))
        write_json(artifact, delivery)
        verify('verify', receipt, '--audit', audit, '--fingerprint', started['fingerprint'],
               '--checkpoint', out / 'retained-head.json')
        checked = verify('verify-artifact', receipt, 'result', '--file', artifact, '--audit', audit,
                         '--fingerprint', started['fingerprint'], '--checkpoint', out / 'retained-head.json')
        events = exported['payload']['events']
        submissions = [event for event in events if event['type'] == 'task.submitted']
        claims = [event for event in events if event['type'] == 'task.claimed']
        if (len(submissions) != 1 or submissions[0]['taskId'] != accepted['id'] or
                len(claims) != 2 or [event['detail']['generation'] for event in claims] != [1, 2]):
            raise RuntimeError('The verified audit does not contain one task and the two claim generations.')
        write_json(out / 'pins.json', {'runtimeId': started['runtimeId'], 'signingFingerprint': started['fingerprint'],
            'tlsCertificateSha256': sha256(ssl.PEM_cert_to_DER_cert(started['config']['ca'])).hexdigest()})
        report = {'format': 'agentcollusion-python-lost-replies/v1', 'kind': 'synthetic-local-fixture',
                  'sameOperator': True, 'modelInference': False, 'taskCount': 1, 'lostReplyCount': 2,
                  'claimGenerations': [1, 2], 'taskId': accepted['id'], 'artifactSha256': checked['sha256']}
    finally:
        clean = cleanup(host, [])
    if not clean:
        raise RuntimeError('The owned host did not stop normally; no success report was written.')
    report['ownedProcessesStopped'] = True
    write_json(out / 'report.json', report)
    print(json.dumps({'valid': True, 'report': str(out / 'report.json'), 'modelInference': False}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', default='work/python-lost-replies', help='A new directory under an existing parent.')
    run_example(Path(parser.parse_args().out).resolve())
