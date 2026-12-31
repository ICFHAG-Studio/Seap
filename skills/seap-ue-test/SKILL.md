---
name: seap-ue-test
description: "Automation discovery, latent assertions, PIE and agent-first UI acceptance; Headless automation -> `references/headless.md`"
---

# Automation discovery, latent assertions and PIE

Before a timed interaction confirm the worker can trigger the target, observe readiness and collect postconditions. Prefer a permitted automated path with equivalent coverage. Never replace a required dialog with a handler-only test. If access is absent, report NOT RUN and route fixture preparation before opening a window.

Choose a logic test for transformations, an automation fixture for object state, a functional map for world interaction and a network session for authority. Confirm registration module, target guards and context flags. List expected individual tests before launch.

Create a fresh report directory. Confirm map and world readiness, perform one action and observe a state transition. A latent command completing is not an assertion. At deadline record the last observation and explicitly fail unmet requirements. Unbind delegates and release test actors even on failure. Repeat with a reset fixture to detect leaked state.

Compare discovered, started and finished tests. Queue empty may mean zero matches. Preserve crashes, failed assertions and incomplete cases separately. A headless run cannot prove rendering or local input. Record engine, binary, arguments, test and artifact per case.

See [headless diagnostics](references/headless.md) for early exit and lingering processes, the [worked procedure](references/field-guide.md) for fixture design, and [agent-first UI acceptance](references/ui-acceptance.md) for interaction, rendering and local input.
