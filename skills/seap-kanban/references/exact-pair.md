# Before using a machine-checked board

Read the host's project policy before creating, linking or completing cards. Check the actual assignees, required tags, prerequisites, metadata fields, tier rules and return route. Use the actual repository role names. If the policy is unreachable or does not match, make a **manual handoff** of the pair, evidence, pending gates and owners; leave the board untouched. A manual ledger cannot release a machine gate. Do not impersonate a worker, drop tags, create an untagged replacement or patch the dispatcher.

For hosts using the following exact-pair contract:

| Card title tag     | Assignee / prerequisites                                                   | Required completion evidence                                                                                          |
| ------------------ | -------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `[gate:review]`    | Independent `reviewer` on the frozen combined diff                         | `metadata.commit`, `metadata.tree` and `verdict: APPROVE` or `REQUEST_CHANGES`                                        |
| `[gate:qa]`        | `qa_engineer`, direct approved review parent                               | Same full lowercase Git IDs and `verdict: PASS` or `FAIL`; missing mandatory evidence cannot pass                     |
| `[gate:landing]`   | Authorized integration owner; direct approved review and passed QA parents | Same source pair, not the target merge result; retain other real prerequisites, including documentation when required |
| `[gate:landing-s]` | Direct approved review parent, only for an explicitly exempt tier S change | Same source pair. Reviewer must record `tier: S` and `qa_required: false`. Otherwise use the QA lane                  |

Read back the actual graph, verdicts and pair. Card completion, short IDs or a green verdict on another revision do not release a gate. On a defect keep downstream work waiting, return the evidence to the same writer and obtain fresh review and required QA for the replacement. If only evidence is missing, keep the original pair. Do not land from a manual review of uncommitted files.

Match the full candidate commit and tree, base, group members and required scenario plan across handoffs. Before accepting QA verify the runtime, target and loaded artifact against build evidence. Missing execution is NOT RUN and untrustworthy prerequisites are BLOCKED; neither may be coerced into a terminal PASS or FAIL to satisfy the host. If a host cannot represent the incomplete outcome, keep the gate held and record it manually. Only the authorized Git owner freezes or integrates; release or publication needs its own explicit human authority. Use `docs/workflow.md` for supported SEAP operations.

For a changed documented contract or top-risk candidate, route QA to a separate documentation revision and then to the existing landing. Keep the required direct review and QA parents; a documentation comment is not a release. Check the active hook and intended staged tree before committing. Compare the recorded pair with the actual post-hook tree before handing over. Recheck ancestry and the live target before local integration. Never infer merge authority from a green gate.
