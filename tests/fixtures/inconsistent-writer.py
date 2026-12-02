"""A deliberately inconsistent writer; this fixture must never be a successful delivery."""

import importlib.util
import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('handoff_example', root / 'examples/handoff.py')
example = importlib.util.module_from_spec(spec)
spec.loader.exec_module(example)
context = json.loads(sys.stdin.buffer.read(1024 * 1024))
client = example.RuntimeClient.from_config(context['config'], timeout_seconds=5)
claim = client.claim(context['taskId'])
task = claim['task']
good = example.write_draft(task)
bad = {'markdown': '# An unaccepted, different draft\n'}
client.put_artifact(task['id'], 'draft', bad, claim['claimToken'])
request = {'to': context['reviewerId'], 'title': 'A deliberately inconsistent fixture review',
           'input': {'draft': good if sys.argv[1] == 'mismatch' else bad},
           'authorityId': task['grantId'], 'expiresAt': task['expiresAt'],
           'requiredArtifacts': ['review'],
           'permissions': [{'operation': 'artifact.write', 'resource': 'review'}]}
example.write_json(Path(context['submissionFile']), {'key': context['childKey'], 'task': request})
child = client.submit(request, context['childKey'], claim_token=claim['claimToken'])['task']
example.wait_for(lambda: client.task(child['id']), lambda value: value['state'] == 'completed')
review = client.artifact(child['id'], 'review')
# Deliberately lie about acceptance, while referencing the actual signed review.
client.complete(task['id'], {'reviewed': True, 'reviewTaskId': child['id'],
                            'reviewSha256': review['sha256']}, claim['claimToken'])
