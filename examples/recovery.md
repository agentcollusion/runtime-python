# Inspect an external effect before authorizing more work

This executable example uses the public Python alpha and Runtime beta.8. It
reserves one **synthetic** inventory item in a local file, then deliberately
throws away the handler's result by throwing an error. The Python caller gets
an `uncertain` invocation. This is a handler failure after a local write, not a
simulation of a lost HTTPS response, a real inventory service or a payment.

After the [source checkout setup](README.md), run:

```text
python examples/recover-effect.py --out work/python-effect-recovery
```

Choose a new output directory; its parent must already exist. No model calls or
external network services are used. Both host processes belong to this example.

1. The recipient claims a narrowly scoped task and invokes the registered tool.
   The fixture records the dispatch and writes its external record before
   raising an error. The original invocation remains `uncertain`.
2. The controller verifies and retains an audit checkpoint, stops the host and
   starts it again with the same durable directory. It requires the original
   signing key, TLS CA and Runtime ID. This is an **orderly restart**, not a
   crash, power-loss or corrupted-storage test.
3. The owner inspects the durable invocation and reads the external record. It
   must match the exact task ID, invocation ID and input, with exactly one
   dispatch. A mismatched record prevents reconciliation and a success report.
4. The owner retains the record and submits its SHA-256 as `effect_observed`.
   The recipient is refused permission to record that observation. An identical
   observation replays; a conflicting observation is rejected.
5. One deliberate tool replay returns the **same uncertain invocation** and
   adds no dispatch. Changed input conflicts. There is no automatic retry loop.
   The recipient completes with the owner observation's digest; this does not
   rewrite the original tool outcome as `returned`.
6. The controller verifies the final audit and receipt against the retained
   head and original signing pin. It checks that the audit contains the exact
   attributed owner observation once, revokes the worker and stops the host.
   Only then does it write `report.json`.

Outputs include the retained submission/key, original invocation, before/after
audits, checkpoint, receipt, pins, exact external evidence and owner observation.
`private/` contains keys, credentials, Runtime database, fixture ledger and logs;
do not upload it. Credentials remain in memory and private pipes, not argv.
The sibling `handoff.py` supplies bounded process and evidence CLI helpers.

The file is a separate local system of record under **one operator**, not an
independent party's authenticated evidence. A real integration must query its
authoritative service, verify the returned observation, and retain enough
context to bind it to this request. An evidence digest records what the owner
asserted; it does not prove that assertion true. Missing evidence is not proof
that no effect occurred. See the [uncertain-call runbook](../docs/uncertain-calls.md)
before deciding whether to issue a separately authorized task.

Signatures and matching history do not establish freshness, organizational or
legal identity, payment settlement, sandboxing or isolation between owners.
