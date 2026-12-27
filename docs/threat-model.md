# Threat model

The example uses synthetic data. Treat caller input and responses from external services as untrusted. The operator controls deployment settings, infrastructure state and the local machine.

| Risk | Implemented control | Operator responsibility |
| --- | --- | --- |
| Untrusted caller | Check tenant, audience, role and scope before inference | Verify both authorized and denied identities in Azure |
| Excessive input or spend | Check byte limit, content type, request rate and output cap | Monitor aggregate quota across users |
| Unreviewed model change | Pinned model version with no automatic upgrade | Track version retirement and review each upgrade |
| A caller skips output checks | The gateway returns only a closed decision | Verify the deployed policy in Azure |
| Content in telemetry | Zero body bytes, no client address, masked query strings | Check new diagnostics before enabling them |
| Backend detail in headers | Remove known deployment and quota headers | Run the sandbox test, which fails on unlisted headers |
| Shared quota exhausted | Per-caller and shared token budgets | Size it to the deployment quota and watch throttling |
| Instruction in ticket text | Fixed prompt, deployment and allowed destinations | Never grant privileges from a label. Sample human overrides |
| Sensitive text in telemetry | Keep token counts and bounded reasons only | Disable request and response body logging at every hop |

## Verification

Run the [local checks](../README.md#run-locally) before deployment and follow the [sandbox runbook](operations.md) for live validation. Keep credentials and sensitive payloads out of logs, screenshots and public issues. On suspected exposure, stop the affected workflow, restrict access and reconcile outstanding operations before restarting.
