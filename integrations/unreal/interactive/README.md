# Opt-in native modal QA runner

Run from the SEAP checkout using Python 3.11+. This runner is separate from the core verifier: its proof is an attachment to QA, not an approval, pin, or complete [Unreal report](../../../docs/install/unreal.md#verification).

```powershell
python -B -m integrations.unreal.interactive PLAN.json --preview
python -B -m integrations.unreal.interactive PLAN.json --apply --approved-plan-sha256 APPROVED_SHA256
```

Preview is the default. It validates the schema and expands the argument vector without probing the desktop or executable, writing files, or launching anything. Review the **entire** plan, command, executable and dependencies; then independently record the SHA-256 of the exact approved plan bytes. For example, PowerShell can display it with `(Get-FileHash -Algorithm SHA256 PLAN.json).Hash.ToLowerInvariant()`. Do not compute approval automatically at apply time. Review any scripts, project content, plugins, configuration and DLLs the command loads: the plan pins the executable bytes only, not those dependencies.

## Prerequisites

- Obtain explicit approval for this exact command and fixture/scenario. Run in a disposable Windows QA environment, ideally a VM with a dedicated QA account and no production data. Use an **already provisioned, currently active named isolated desktop** on `WinSta0`; start the runner itself on that desktop. The runner does not create, switch to, or activate a desktop or window. The normal `Default` desktop and Windows system desktops are refused. The operator must keep the isolated desktop exclusive, with no other users/automation driving it. A matching desktop name does not itself prove exclusivity.
- Use a trusted, direct `.exe` in the same desktop and security context that owns the dialog itself, not a shell, launcher, helper PID or an already-running instance. The project command must run only the approved test, honor `-UserDir` and `-abslog`, not spawn subprocesses, and isolate **all** its mutable state (e.g. UE derived data, plugins and platform services) from real projects and profiles. The runner provides a minimal environment and fresh `UserDir`/log, not a sandbox or process-tree manager.
- Use absolute local paths and a fresh, nonexistent `run_dir` under an existing, private, writable parent on a local filesystem. No concurrent writers, path redirects or hard-linked evidence files. Never place the run directory in the shared checkout. Use a new path and review a new plan for each run. Keep the plan and artifacts private if they contain project paths or data.
- The dialog must be a standard Win32 `#32770` modal with a visible disabled owner in the same UI thread, exactly one matching visible `Static` message and one enabled visible direct `Button` with the approved label and numeric control ID. Use exact **raw** Win32 text (including case and any accelerator markup) and account for OS localization. Slate/UMG, custom dialogs, ownerless windows, controls in nested containers, and dialogs on another process/desktop are not supported.

## Plan and Windows fixture

The plan below is for the bundled optional fixture. **Replace** all example paths and `exe_sha256` with actual values. In PowerShell, use `(Get-FileHash -Algorithm SHA256 'C:\QA\Python\python.exe').Hash.ToLowerInvariant()` for the executable digest; set `cwd` to the toolkit root. The fixture deliberately calls real `MessageBoxW`, records its return value, writes a disposable save and responds to a subsequent UI-thread probe. It is not an Unreal test; fixture success proves only this Win32 flow on that setup. Do not run it on a user's desktop. If the machine localizes the OK label, review and update the exact raw button text in the plan before approval. A locale mismatch is a failure, not a reason to weaken matching.

```json
{
  "schema": 1,
  "argv": [
    "C:/QA/Python/python.exe",
    "-B",
    "-m",
    "integrations.unreal.interactive.fixture",
    "--desktop",
    "IsolatedQA",
    "-UserDir={user_dir}",
    "-abslog={log}"
  ],
  "exe_sha256": "REPLACE_WITH_LOWERCASE_SHA256",
  "cwd": "C:/QA/SEAP",
  "run_dir": "C:/QA/Runs/fixture-01",
  "desktop": "IsolatedQA",
  "timeout_seconds": 30,
  "dialog": {
    "title": "SEAP QA Fixture",
    "message": "Create the fixture save?",
    "button": "OK",
    "button_id": 1
  },
  "result": 1,
  "save": "fixture.sav"
}
```

The only argument templates are the two literal isolation switches above. Use argument elements without embedded quotes, even if paths contain spaces. `save` is relative to `UserDir` using `/`; it must be absent before the test action and must become a single-link regular file. For a negative native check on the isolated desktop, approve a separate plan with a fresh run path and an incorrect `button_id`. Expect `FAIL` and no `click_dispatched` proof. Never retry blindly after a dispatch error: an OS timeout can occur after delivery.

## Project protocol

The project's trusted test hook supplies the trigger implementation and the assertions; the runner does not add console commands or press keys. It gives the child `SEAP_INTERACTIVE_RUN_ID` (fresh random identifier), `SEAP_INTERACTIVE_TRIGGER` and `SEAP_INTERACTIVE_CONTROL` (absolute paths for exclusive one-shot requests). `TEMP` and `TMP` point into the run's `UserDir`. The hook should perform stateful work on the UI/game thread, not from a side process or a watcher that can respond while the main thread is stalled.

1. Once the test target is initialized and controllable, flush `ready` to the project log. Native launch sets `WinSta0\<desktop>` through `CreateProcessW`; the original child thread must have initialized Win32 UI on that desktop and must remain alive. After `ready`, the runner queries the thread's actual desktop and requires it to be the approved active input desktop before publishing the trigger. Wait for the trigger file to contain a **complete** line equal to the run ID; only then open the specific modal from the owned child. Do not handle the dialog any other way during the run.
2. Read and flush the **actual** native dialog return value once the modal returns. On the approved action, actually commit and close the save; read and report its SHA-256. Do not generate either marker from the expected plan values.
3. The runner waits for dialog and control destruction, owner reactivation, actual result, and matching save bytes. Only then does it publish a new random challenge in the control request. The project must consume the complete challenge line and execute a meaningful continued-control assertion (e.g. route a test command through the now-unblocked game thread and verify its state change). Flush the exact challenge only if that assertion succeeds.

Create the fresh `-abslog` file in the child and keep it append-only and readable by the runner during the scenario. Emit complete ASCII protocol lines starting at column one (LF or CRLF; no editor log prefix), in order, exactly once per run. Ordinary log lines may coexist but do not count:

```text
SEAP-INTERACTIVE <run-id> ready
SEAP-INTERACTIVE <run-id> result 1
SEAP-INTERACTIVE <run-id> saved <observed-lowercase-sha256>
SEAP-INTERACTIVE <run-id> control <fresh-challenge>
```

## Evidence and limits

`proof.json` records the plan and executable hashes, expanded command, expected dialog, captured PID/thread/HWNDs, `child_desktop_verified` when the pre-trigger native binding check succeeds, dispatch status, observed result, save hash, control challenge, observed markers, verdict and teardown. Preserve it with `project.log`, `stdio.log`, request files and the untouched save. Compare the proof against the approved plan and raw log; the runner checks consistency, not authenticity of a dishonest project hook. The post-control hash must still match the save marker. Evidence is not a continuous observation of game input or proof of general save correctness.

- Exit `0`: `PREVIEW` (no evidence) or `PASS` (`native_dialog_verified: true`); distinguish by JSON status. `2`/`BLOCKED`: bad approval or missing prerequisites, no test executed. `1`/`FAIL`: execution, validation, cleanup or evidence failed. `130`: interrupted. If the run directory could not be created, use stdout diagnostics.
- The runner never sends global input, forces foreground activation, or searches by process name. It validates the exact owned window/button, requires current foreground and focus, revalidates immediately before one targeted `BM_CLICK`, and checks positive postconditions. Win32 cannot atomically combine those checks with delivery; exclusive isolation and a cooperative stable child are required. The runner stops only the process handle it launched, including on test failure, and leaves artifacts for review. Forceful stop is for disposable runs only, not graceful editor shutdown.
- The run shares one monotonic deadline for scenario polling, messages and artifact verification after preflight. Executable hashing and cleanup have separate bounds on normal local resources. Blocking OS I/O or OS-level process creation is not hard-preempted. The project log is capped at 16 MiB; use a dedicated small log.
- Run `python -B -m unittest discover -s tests -p 'test_interactive*.py'` for disposable child and deterministic backend checks. Use a directly executable Python installation rather than a Windows Store app alias, which cannot be hashed or used as the owned child. The tests use no desktop. An injected backend can produce `SIMULATED_PASS` only; it cannot set `native_dialog_verified` or become native QA evidence.
