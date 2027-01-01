# A handoff a reviewer can repeat

Use this when someone else needs to verify a change. A short comment in the existing issue or pull request is enough. For a documentation edit, a rendered preview and a link check may be all you need.

## Before implementation

```text
Outcome: What can the user do after this change?
Boundary: What must stay unchanged?
Check: What setup and action would demonstrate the outcome?
Expected: What should an observer see, including a failure case?
```

## After implementation

```text
Revision: Commit or an explicit description of the uncommitted snapshot.
Environment: Relevant tool, runtime, target and build versions.
Checks: One result per claim, with the command or scenario and observation.
Evidence: A reproducible example or a sanitized report reference.
Remaining work: Missing evidence, risks, and who can resolve them.
```

Do not copy a result to a different build just because the branch name matches.

## Example: preserve record IDs

```text
Outcome: Exporting previously imported records preserves each ID.
Boundary: Do not change the file format.
Check: Import a record with ID 0012, export it and compare the ID as text.
Expected: The exported ID is 0012, not 12.
```

The [sample report](examples/report.json) shows why two passing checks can still leave work open:

```text
Import: PASS — the importer accepted the input.
Export: PASS — the exporter wrote an existing record.
ImportThenExport: NOT RUN — nobody exported the imported record.
Next: Run the round trip on the same artifact and compare both IDs.
```

## Reading a test report

- **PASS:** All required checks passed on the intended artifact.
- **FAIL:** A check failed, for example the exported ID lost its leading zeros. Record it even if another check did not run.
- **BLOCKED:** A prerequisite is missing or the artifact cannot be tied to the requested revision.
- **NOT RUN:** A required check was skipped or no test matched the filter. A zero exit code alone does not count.

A crash is a failure of the run, not evidence that a specific assertion failed.

## Plan verification and preflight acceptance checks

Run `python -B -m pipeline.evidence_plan` from a SEAP checkout that contains the planner, with Python 3.11 or newer. Give it a schema 1 JSON request: the frozen candidate identity, checks for each task, distinct interaction checks for a group, and a current availability snapshot. For each task and interaction, declare the execution method, responsible role, repository-relative scope, required resources, capabilities, conditions and dependencies.

The planner checks prerequisites; it does not run tests. It compares the requested method, scope and capabilities with what the role declares it can do. The named resources must be available and every required condition must be `true`. A dependency names a task or interaction, not an individual check. It needs a completion receipt with `source: "observed"`, `verdict: "PASS"` and the exact candidate commit and tree, with its own dependencies confirmed. Unknown dependencies and cycles are invalid input.

Read `preflight` for each task's and interaction's status and blockers. Exit `0` (`READY`) means the selected checks are executable according to the supplied snapshot; exit `1` (`BLOCKED`) means to inspect `reason` and the blockers, resolve the prerequisites with their owners, then refresh the request. Exit `2` (`ERROR`) means to fix the input before retrying. A blocked check is not waived. The returned `plan` is the complete input to `pin` and `verify`; `selected_checks` is only a scheduling recommendation, never a replacement for the plan.

For a real handoff, add `--project ROOT` after the request path. Use Git on `PATH` and point `ROOT` at the clean, frozen worktree root with its approved project settings. This checks the exact commit and tree, requires the SEAP verification provider and permitted group size, and checks any required Unreal `ue` descriptor identity. Use the same harness selection as for `pin` and `verify` (`--harness hermes` after the request path if selected explicitly). Without `--project`, `READY` is only a snapshot consistency result. In either case the planner cannot authenticate the snapshot, reserve resources, grant scope or authority, dispatch work, approve anything, observe execution or waive a gate. Follow the [evidence workflow](workflow.md#check-the-evidence) for independent approval and final verification.

### Choose how to run each check

Set `method` in the planner request to match how the check will run:

| Method         | Required observations                                  |
| -------------- | ------------------------------------------------------ |
| `AUTOMATED`    | Runs unattended; no interactive input probe.           |
| `AGENT_DRIVEN` | Confirm `input-probed` and `target-confirmed`.         |
| `ASSISTED`     | Also confirm `operator-ready` and `channel-confirmed`. |
| `MANUAL_ONLY`  | Also confirm `manual-necessity-reviewed`.              |
| `UNAVAILABLE`  | The planner cannot mark the check ready.               |

Legacy method names retain their existing behavior. For interactive checks, global conditions alone are not enough. Read the key at `preflight[task].blockers.probes[check].key`, run the input probe on the actual target and record the observed condition names as an array under `available.probes[key]`. Each key identifies the candidate, task, check, method, role, scope and resources. Discard observations if the environment or operator changes. These records describe prerequisites, not proof that the test ran.

### Run a disposable preflight

Save this synthetic request as `request.json` in a disposable scratch directory outside the checkout. The commit and tree are placeholders of the correct shape, not a real candidate, and there are no approvals or completion receipts.

```json
{
  "schema": 1,
  "candidate": {
    "commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "tree": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "engine": "Python",
    "target": "records"
  },
  "tasks": {
    "import": {
      "checks": ["Import"],
      "method": "manual",
      "role": "qa",
      "scope": ["src/records"],
      "resources": ["test-slot"],
      "capabilities": ["records"],
      "conditions": ["fixture-ready"],
      "depends": []
    },
    "export": {
      "checks": ["Export"],
      "method": "manual",
      "role": "qa",
      "scope": ["src/records"],
      "resources": ["test-slot"],
      "capabilities": ["records"],
      "conditions": ["fixture-ready"],
      "depends": []
    }
  },
  "interactions": {
    "RoundTrip": {
      "method": "manual",
      "role": "qa",
      "scope": ["src/records"],
      "resources": ["test-slot"],
      "capabilities": ["records"],
      "conditions": ["fixture-ready"],
      "depends": []
    }
  },
  "available": {
    "roles": {
      "qa": {
        "methods": ["manual"],
        "scope": ["src"],
        "capabilities": ["records"]
      }
    },
    "resources": ["test-slot"],
    "conditions": { "fixture-ready": true },
    "completed": {}
  }
}
```

From the SEAP checkout in a POSIX shell, set `SCRATCH` to the absolute path of that directory and run the read-only preview (no Git project required):

```sh
python -B -m pipeline.evidence_plan "$SCRATCH/request.json"
```

Expect `advisory_only: true`, `status: "READY"`, `mode: "FULL"`, and `selected_checks: ["Import", "Export", "RoundTrip"]`, with exit `0`. In the scratch request only, change `available.resources` to `[]` and rerun. Expect exit `1` with `preflight.RoundTrip.blockers` equal to `{"resources": ["test-slot"]}`, an empty `selected_checks`, and the same complete `plan`. Restore the resource in the scratch request to reproduce `READY`. Neither result is evidence that any check ran.

### Repeat missing evidence only

Record the planner's `execution_fingerprint` with the original execution. To request `EVIDENCE_ONLY`, add a `repeat` object to the request and supply `--project ROOT`. The repeat requires all of the following:

- `approved_pin`: the fingerprint independently recorded at approval of the unchanged complete plan and candidate under the same toolkit, effective settings and provider selection. Computing a pin is not approval.
- `execution_fingerprint`: the value recorded with the prior execution, matching the unchanged task and interaction declarations. Do not backfill it from a new run.
- `report`: the prior report in `verify` format. It must assess as `NOT RUN` against that pin, with only missing or explicitly `NOT RUN` checks outstanding. A failed build, failed check, runtime incident, blocked report or already passing report is not eligible.
- `build`, `qa` and `artifact`: separate, trustworthy observations of the build, the artifact loaded for QA and the artifact now available to repeat. Each must contain `source: "observed"`, `commit`, `tree`, `engine`, `target`, `binary` (the matching artifact SHA-256) and `ue` when required. Do not copy expected values to manufacture observations.

If the original approval used a different toolkit distribution, supply the **original approved, independent controller** explicitly. Run the planner outside the candidate checkout. Obtain `CONTROLLER`, `CONTROLLER_COMMIT`, `CONTROLLER_TREE` and the approved pin through the independent approval handoff, not from the request or candidate. Use the original harness choice; the example shows an explicit Hermes choice:

```sh
python -B -m pipeline.evidence_plan "$SCRATCH/request.json" --project "$ROOT" --harness hermes \
  --controller "$CONTROLLER" --controller-commit "$CONTROLLER_COMMIT" --controller-tree "$CONTROLLER_TREE"
```

The planner checks the controller's clean commit and tree before and after running its read-only `pin` on the full plan. The result must match the approved pin. This comparison does not create a new approval, identify the approver or run `verify`. Use a trusted controller checkout without local or ignored executable overrides. Do not point the flag at the candidate or use a new pin to bypass a mismatch. If the original controller is unavailable, stop rather than substituting another distribution.

The planner reruns preflight for the missing checks and recommends only those checks if their prerequisites are met. If it blocks, stop and resolve the cause; changed identities or requirements need fresh review and evidence, not a narrower plan. Preserve prior results and failures, add only newly observed results, and run `verify` from the original approved controller against the **full** plan using the independently recorded approved pin. An evidence-only recommendation is not a passing report or permission to land.

[Back to SEAP](../README.md)
