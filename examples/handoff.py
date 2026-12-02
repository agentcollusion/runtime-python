"""Two synthetic Python agents, a real Runtime host, and verified delivered artifacts."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Queue
import ssl
import subprocess
import sys
from threading import Thread
import time
from uuid import uuid4

from agentcollusion_runtime import RuntimeClient, utc_timestamp

ROOT = Path(__file__).resolve().parents[1]
HIDDEN = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0


def write_json(file: Path, value):
    with file.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=True, indent=2)
        stream.write('\n')


def read_started(host):
    ready = Queue()
    Thread(target=lambda: ready.put(host.stdout.readline(1024 * 1024 + 1)), daemon=True).start()
    line = ready.get(timeout=30)
    if not line or len(line) > 1024 * 1024:
        raise RuntimeError('The local Runtime host did not start with a bounded reply.')
    return json.loads(line)


def wait_for(read, accept, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = read()
        if accept(value):
            return value
        time.sleep(0.1)
    raise RuntimeError('The local example did not finish before its deadline.')


def write_draft(task):
    # Replace this deterministic function with your own agent's work.
    return {'markdown': '# Python handoff\n\nA writer delegates a review and delivers a verified artifact.\n'}


def review_draft(task):
    # This is a fixed fixture check, not model inference or human acceptance.
    text = task['input']['draft']['markdown']
    return {'accepted': text.startswith('# Python handoff\n') and 'verified artifact' in text,
            'method': 'deterministic-local-fixture'}


def run_worker(role):
    raw = sys.stdin.buffer.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError('Example configuration is too large.')
    context = json.loads(raw.decode('utf-8'))
    client = RuntimeClient.from_config(context['config'], timeout_seconds=5)
    if role == 'reviewer':
        inbox = wait_for(client.inbox, lambda value: any(item['claimable'] for item in value['tasks']))
        task_id = next(item['id'] for item in inbox['tasks'] if item['claimable'])
        claim = client.claim(task_id)
        review = review_draft(claim['task'])
        client.put_artifact(task_id, 'review', review, claim['claimToken'])
        client.complete(task_id, {'accepted': review['accepted']}, claim['claimToken'])
        return

    claim = client.claim(context['taskId'])
    task = claim['task']
    draft = write_draft(task)
    client.put_artifact(task['id'], 'draft', draft, claim['claimToken'])
    child_input = {'to': context['reviewerId'], 'title': 'Review the synthetic Python draft',
                   'input': {'draft': draft}, 'authorityId': task['grantId'],
                   'expiresAt': task['expiresAt'], 'requiredArtifacts': ['review'],
                   'permissions': [{'operation': 'artifact.write', 'resource': 'review'}]}
    # Retain the exact request and key before submitting. No automatic replay.
    write_json(Path(context['submissionFile']), {'key': context['childKey'], 'task': child_input})
    child = client.submit(child_input, context['childKey'], claim_token=claim['claimToken'])['task']
    ended = wait_for(lambda: client.task(child['id']), lambda value: value['state'] in {'completed', 'failed', 'cancelled'})
    if ended['state'] != 'completed':
        raise RuntimeError('The reviewer did not complete its task.')
    review = client.artifact(child['id'], 'review')
    if review['value'].get('accepted') is not True:
        raise RuntimeError('The fixture review did not accept this draft.')
    client.complete(task['id'], {'reviewed': True, 'reviewTaskId': child['id'],
                    'reviewSha256': review['sha256']}, claim['claimToken'])


def start_process(argv, private: Path, label: str, *, stdout=subprocess.DEVNULL):
    descriptor = os.open(private / f'{label}.stderr.log', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'wb') as error:
        return subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.PIPE, stdout=stdout,
                                stderr=error, creationflags=HIDDEN)


def send_config(process, config):
    try:
        try:
            process.stdin.write(json.dumps(config).encode('utf-8'))
        finally:
            process.stdin.close()
    except OSError:
        raise RuntimeError('The worker exited before receiving its private configuration.') from None
    finally:
        process.stdin = None


def stop_process(process):
    if process.stdin is not None:
        try:
            process.stdin.close()
        except OSError:
            pass
    if process.poll() is not None:
        return process.returncode == 0
    try:
        process.wait(timeout=8)
        return process.returncode == 0
    except subprocess.TimeoutExpired:
        process.kill()  # This is only the child started by this example.
        process.wait(timeout=8)
        return False


def wait_for_workers(processes):
    end = time.monotonic() + 30
    while time.monotonic() < end:
        codes = [process.poll() for process in processes]
        if any(code is not None and code != 0 for code in codes):
            raise RuntimeError('A Python worker failed; see the private worker logs.')
        if all(code == 0 for code in codes):
            return
        time.sleep(0.05)
    raise RuntimeError('The Python workers exceeded their shared deadline.')


def cleanup(host, workers):
    clean = True
    for process in workers:
        try:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=8)
        except BaseException:
            # Still attempt every remaining owned process before propagating the
            # original failure or refusing a success report.
            clean = False
    if host is not None:
        try:
            clean = stop_process(host) and clean
        except BaseException:
            clean = False
        finally:
            try:
                host.stdout.close()
            except BaseException:
                clean = False
    return clean


def verify(*args):
    cli = ROOT / 'node_modules/@agentcollusion/runtime/bin/agentcollusion.mjs'
    result = subprocess.run(['node', str(cli), *map(str, args)], cwd=ROOT,
                            capture_output=True, timeout=20, creationflags=HIDDEN)
    if result.returncode:
        raise RuntimeError('The existing Runtime evidence CLI rejected an export.')
    value = json.loads(result.stdout)
    if value.get('valid') is not True:
        raise RuntimeError('The existing Runtime evidence CLI did not confirm validity.')
    return value


def retain_checkpoint(audit: Path, checkpoint: Path, fingerprint: str):
    verify('verify', audit, '--fingerprint', fingerprint)
    result = subprocess.run(['node', str(ROOT / 'node_modules/@agentcollusion/runtime/bin/agentcollusion.mjs'),
        'checkpoint', str(audit), '--out', str(checkpoint), '--fingerprint', fingerprint],
        cwd=ROOT, capture_output=True, timeout=20, creationflags=HIDDEN)
    if result.returncode != 0 or not checkpoint.is_file():
        raise RuntimeError('The Runtime evidence CLI did not retain the verified audit head.')


def run_example(out: Path):
    # Reserve a new output, never overwrite a previous run or its credentials.
    out.mkdir(mode=0o700)
    private = out / 'private'
    private.mkdir(mode=0o700)
    (out / '.gitignore').write_text('private/\n', encoding='utf-8')
    host = None
    workers = []
    report = None
    stopped = True
    try:
        host = start_process(['node', str(Path(__file__).with_name('runtime-host.mjs')),
                              str(private / 'runtime')], private, 'host', stdout=subprocess.PIPE)
        started = read_started(host)
        owner = RuntimeClient.from_config(started['config'], timeout_seconds=5)
        writer = owner.create_agent({'id': 'python-writer'})
        reviewer = owner.create_agent({'id': 'python-reviewer'})
        keys = {'root': str(uuid4()), 'child': str(uuid4())}
        write_json(out / 'submission-keys.json', keys)
        request = {'to': writer['id'], 'title': 'Deliver a reviewed Python draft', 'input': {'fixture': True},
                   'expiresAt': utc_timestamp(datetime.now(timezone.utc) + timedelta(minutes=5)),
                   'requiredArtifacts': ['draft'], 'delegable': True, 'permissions': [
                       {'operation': 'artifact.write', 'resource': 'draft'},
                       {'operation': 'artifact.write', 'resource': 'review'},
                       {'operation': 'task.submit', 'resource': reviewer['id']}]}
        write_json(out / 'root-submission.json', {'key': keys['root'], 'task': request})
        task = owner.submit(request, keys['root'])['task']
        for role, identity in [('reviewer', reviewer), ('writer', writer)]:
            process = start_process([sys.executable, str(Path(__file__)), '--worker', role], private, role)
            workers.append(process)
            context = {'config': {**started['config'], 'token': identity['token']}}
            if role == 'writer':
                context.update(taskId=task['id'], reviewerId=reviewer['id'], childKey=keys['child'],
                               submissionFile=str(out / 'child-submission.json'))
            send_config(process, context)
        wait_for_workers(workers)
        final = owner.task(task['id'])
        if final['state'] != 'completed' or final['result'].get('reviewed') is not True:
            raise RuntimeError('The writer did not deliver a reviewed result.')
        child_id = final['result']['reviewTaskId']
        child = owner.task(child_id)
        if (child['state'] != 'completed' or child['to'] != reviewer['id'] or
                child['from'] != writer['id'] or child['parentTaskId'] != task['id'] or
                child['parentGeneration'] != final['generation']):
            raise RuntimeError('The review is not a completed child of this task.')
        # Close issued agent authority before the final audit export.
        owner.revoke_agent(writer['id'])
        owner.revoke_agent(reviewer['id'])
        audit = out / 'audit.json'
        write_json(audit, owner.audit())
        checks = []
        verified_values = {}
        for label, task_id, artifact_id in [('writer', task['id'], 'draft'), ('reviewer', child_id, 'review')]:
            receipt = out / f'{label}-receipt.json'
            artifact = out / f'{artifact_id}.json'
            write_json(receipt, owner.receipt(task_id))
            value = owner.artifact(task_id, artifact_id)
            write_json(artifact, value['value'])
            verify('verify', receipt, '--audit', audit, '--fingerprint', started['fingerprint'])
            checked = verify('verify-artifact', receipt, artifact_id, '--file', artifact,
                             '--audit', audit, '--fingerprint', started['fingerprint'])
            if checked['sha256'] != value['sha256']:
                raise RuntimeError('The delivered artifact digest differs from the verified export.')
            if label == 'reviewer' and checked['sha256'] != final['result']['reviewSha256']:
                raise RuntimeError('The writer referenced a different review artifact.')
            verified_values[artifact_id] = value['value']
            checks.append({'role': label, 'taskId': task_id, 'artifactId': artifact_id,
                           'sha256': checked['sha256'], 'verified': True})
        draft = verified_values['draft']
        review = verified_values['review']
        if not isinstance(draft, dict) or set(draft) != {'markdown'} or not isinstance(draft['markdown'], str):
            raise RuntimeError('The verified draft does not match the example document format.')
        if child['input'].get('draft') != draft:
            raise RuntimeError('The verified delivery differs from the draft submitted for review.')
        if not isinstance(review, dict) or review.get('accepted') is not True:
            raise RuntimeError('The verified review did not accept the delivered draft.')
        with (out / 'result.md').open('x', encoding='utf-8', newline='') as stream:
            stream.write(draft['markdown'])
        write_json(out / 'pins.json', {'runtimeId': started['runtimeId'], 'signingFingerprint': started['fingerprint'],
            'tlsCertificateSha256': sha256(ssl.PEM_cert_to_DER_cert(started['config']['ca'])).hexdigest()})
        report = {'format': 'agentcollusion-python-handoff/v1', 'kind': 'synthetic-local-fixture',
                  'sameOperator': True, 'modelInference': False, 'writerPid': workers[1].pid,
                  'reviewerPid': workers[0].pid, 'checks': checks}
    finally:
        stopped = cleanup(host, workers)
    if not stopped:
        raise RuntimeError('An owned process did not stop normally; no success report was written.')
    report['ownedProcessesStopped'] = True
    write_json(out / 'report.json', report)
    print(json.dumps({'valid': True, 'report': str(out / 'report.json'), 'modelInference': False}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', default='work/python-handoff', help='A new directory under an existing parent.')
    parser.add_argument('--worker', choices=['writer', 'reviewer'], help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        run_worker(args.worker)
    else:
        run_example(Path(args.out).resolve())


if __name__ == '__main__':
    main()
