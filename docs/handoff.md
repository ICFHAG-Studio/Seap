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

[Back to SEAP](../README.md)
