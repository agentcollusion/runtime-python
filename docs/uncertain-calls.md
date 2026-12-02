# Inspect an uncertain Python handoff

For Python alpha `0.1.0a1` with Runtime `0.1.0-beta.8`. On writing requests, `ClientError`
and `TransportError` (including `ProtocolError`) conservatively carry
`may_have_committed=True`. This proves neither an effect nor its absence. Local
validation can fail before submission without that flag. The client never retries.

The [executable recovery example](../examples/recovery.md) writes a synthetic
external record, preserves an uncertain invocation across an orderly restart,
records an owner observation and verifies that replay adds no dispatch.
The [lost-reply example](../examples/lost-replies.md) separately drops actual
submission and claim replies and recovers one task using the retained key and
host-reported lease eligibility.

1. **Pause further effects.** Retain the exact request, its caller-generated
   submission key, sender identity, task/tool IDs and responses. Inspect the host
   and external system before authorizing more work. A new task or key can
   create new work.
2. **Choose the matching recovery path.**
   - **Submission:** inspect available host state. If deliberately replaying
     the intended submission, use `submit(task, retained_key)` from the same
     authorized sender with the exact retained request. Do not generate a new
     key or change actors as a fallback.
   - **Claim:** a lost reply can discard a committed claim token. Inspect the
     task and allow lease recovery; do not blindly claim again. A small response
     cap can cause the same loss. The default 64 MiB cap is also the maximum.
   - **Tool:** the owner uses `inspect_tool(invocation_id)`. If the ID was lost,
     export `audit()` and find the known task/tool's `tool.started` event in
     `payload.events`; `detail.invocationId` supplies the ID. Verify saved
     evidence before relying on it. Missing information is not proof of no effect.
3. **Resolve uncertain tool effects as the owner.** Check independent evidence,
   retain it, and record one observation when appropriate:

   ```python
   observation = {"disposition": "effect_observed", "evidenceSha256": evidence_sha256}
   owner.reconcile_tool(invocation_id, observation)
   ```

   `evidence_sha256` is the SHA-256 digest of that retained evidence;
   `effect_not_observed` is the other disposition. Reconciliation is an attributed
   assertion. It does not rerun the tool or change its original outcome. This
   step applies to uncertain tool calls, not every submission or claim.
4. **Preserve the dispatch boundary.** Tool replay is keyed by task ID and tool
   ID, even after a claim changes. A current authorized claim and identical input
   return the existing invocation; changed input conflicts. Another invocation
   requires a separate explicitly authorized task after inspecting prior effects.
5. **Close under the right authority.** The recipient can `complete` or `fail`
   with its current claim. Completion also requires required artifacts and child
   tasks resolved. The owner or issuing actor can `cancel`. A completed task or
   model verdict does not prove external success.

From a project with Runtime installed, verify saved audits, receipts and JSON
artifacts using independently pinned signing fingerprints and retained heads:

In beta.8, the artifact command below applies to `completed` or `failed` task
events. A cancellation receipt can verify the cancellation; it does not bind
partial artifacts as delivered outputs. A verified artifact from a failed task
also does not establish acceptance.

```text
npm exec -- agentcollusion verify audit.json --fingerprint TRUSTED_SHA256 --checkpoint retained-head.json
npm exec -- agentcollusion verify receipt.json --audit audit.json --fingerprint TRUSTED_SHA256 --checkpoint retained-head.json
npm exec -- agentcollusion verify-artifact receipt.json draft --file draft.json --audit audit.json --fingerprint TRUSTED_SHA256 --checkpoint retained-head.json
```

Replace placeholders with independently recorded values and the actual JSON
artifact. With no earlier head, independently verify the first audit and retain
its checkpoint under verifier control; never silently replace an existing pin
or head. Matching history does not establish freshness or external success, or
detect forks wholly after the retained head. Keep the original signed export.

Python does not verify Ed25519 itself. Neither client nor signed evidence
establishes process sandboxing, legal identity, settlement or cross-owner
production isolation.
