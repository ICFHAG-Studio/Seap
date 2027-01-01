---
name: seap-game
description: "Design a playable loop and acceptance scenario"
---

# Design a playable loop and acceptance scenario

Describe the player verb, legal initial state, resource cost, feedback and failure recovery. Decide which system owns simulation, which consumes it for presentation, and what survives reset. Reuse an existing mechanic or tuning surface before implementing another controller.

## Vertical slice

Build the smallest repeatable scenario, including one rejected action. For placement, preview a valid surface, rotate near a boundary, commit once, then cancel a second preview. Count placed objects, charges and collision state; verify the canceled object never enters persistence. Repeat after a save or ownership change when relevant.

Separate objective assertions from feel. For human review provide input device, camera, map, repeatable controls and two distinguishable tuning options. Do not infer responsiveness from a still image. Preserve a baseline and compare representative workloads before trading precision for performance.

Before assigning the slice, make objective acceptance executable by an agent: name the candidate and artifact, fixture, device and input sequence, observable result, negative control, deadline, cleanup and evidence. Prefer automation or authorized UI interaction on an owned stand; for Unreal follow the installed Unreal test procedure's agent-first UI reference when available. Record an unavailable objective check as incomplete and route the prerequisite to the team. Ask the authorized human for product intent, feel or risk decisions, not routine gameplay QA; preserve the decision and its scope separately from objective evidence.
