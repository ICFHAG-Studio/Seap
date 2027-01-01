---
name: seap-qa
description: Verify behavior and isolate incomplete acceptance.
---

# Build a criterion-level evidence matrix

Require independent approval for the exact commit, tree and group before formal acceptance. Match the loaded binary, target, environment and inputs. An editor with the right name can still be running the previous build. Without provenance mark the affected checks BLOCKED.

For each requirement define setup, action, observation, deadline and cleanup. Keep a passing control and a negative case. Include an interaction scenario for grouped changes. Use the cheapest representative fixture, not a substitute for the claimed environment. Confirm test discovery and completion separately. Never change production code or weaken a baseline to obtain a pass.

## Editor failures

Keep editor-integration pilot evidence separate from required acceptance checks. A connection or a scripted scene action does not establish the game behavior specified by the plan.

Treat a crash, failed assertion, failed test or `Ensure condition failed` during verification as FAIL even if the expected visual result appeared. Stop acceptance, preserve the first log context, record the incident and return for diagnosis. Compare Accessed None and other errors with a matching control. Block a check whose result cannot be observed reliably. Keep retries separate.

## Outcomes

- PASS: the matching observation completed and met the criterion.
- FAIL: the observed outcome contradicted it. Record first divergence and frequency.
- BLOCKED: a prerequisite prevents trustworthy testing. Identify its owner.
- NOT RUN: no completed execution. Name the missing case.

Preserve failures alongside retries. Release owned resources only after cleanup. Return the tested pair, scenario results, artifact locations, residual risk and necessary documentation or human acceptance. A code correction needs a fresh review; missing evidence alone does not need an artificial revision.

See [reconnect control](references/reconnect.md).
